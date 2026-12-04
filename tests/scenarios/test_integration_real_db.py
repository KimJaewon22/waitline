"""통합 검증: 실제 저장 도구(SQLite)·계산 엔진·웹 문구를 연결해 T11~T16, T18, T23·T24, T28을 확인한다.

모든 테스트는 격리된 임시 DB(reset_to_seed)와 기준 시각 12/10 16:00 KST 에서 시작한다.
상태 변경은 MCP 에 등록된 핸들러(all_handlers)로만 하고, DB 를 테스트 코드에서 직접 고치지 않는다.
(sqlite 직접 조회는 '저장값 확인'에만 쓴다.) 외부 모델/API 는 호출하지 않는다.
"""
import sqlite3
from datetime import datetime

import pytest

from contracts import clock, seed
from contracts.models import AttendanceStatus, ConditionKind, Source, SourceKind
from contracts.tool_specs import (CompareOptionsIn, CorrectReservationIn, CostIn, ErrorCode, LastWaitIn,
                                 MoveLocationIn, OptionKind, OptionSpec, RecordAttendanceIn,
                                 ReservationIdIn, SetBufferIn, SetConditionIn, TravelFeasibilityIn, TripIdIn)
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.chat.service import demo
from mcp_server.server import all_handlers
from mcp_server.store import db
from web import conversation

H = all_handlers()
KST = clock.KST
TRIP = seed.TRIP_JEJU


def kst(m, d, hh, mm=0):
    return datetime(2026, m, d, hh, mm, tzinfo=KST)


@pytest.fixture
def team(tmp_path, monkeypatch):
    """격리된 테스트 DB + 팀(DB) 모드 + 기준 시각."""
    previous_path, previous_source = db._path, get_data_source()
    db.init_db(str(tmp_path / "integration.sqlite"))
    db.reset_to_seed()  # StoreDataSource 도 함께 연결된다
    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.delenv("BE_AGENT_URL", raising=False)
    demo.reset()
    clock.set_now(seed.BASE_TIME)
    try:
        yield tmp_path / "integration.sqlite"
    finally:
        clock.reset()
        db._path = previous_path
        set_data_source(previous_source)


# ---------- 도구 호출 도우미 (모두 MCP 핸들러) ----------
CALLS = []


def call(name, args):
    out = H[name](args)
    CALLS.append(name)
    return out


def set_reply(at, *, actor=seed.USER, user=seed.MINSU):
    """민수의 답변 예정 시각 기록. actor 가 다르면 일행이 대신 전달한 것으로 저장된다."""
    out = call("record_attendance", RecordAttendanceIn(
        actor_id=actor, trip_id=TRIP, user_id=user, status=AttendanceStatus.PENDING, expected_reply_at=at))
    assert out.ok, out.error
    return out


def decisions(rid, actor=seed.USER, room=None):
    out = call("calc_last_wait", LastWaitIn(actor_id=actor, room_id=room, reservation_id=rid))
    assert out.ok, out.error
    return {d.kind: d for d in out.decisions}


def set_min(n, actor=seed.USER):
    return call("set_condition", SetConditionIn(actor_id=actor, room_id="G01", trip_id=TRIP,
                                                kind=ConditionKind.MIN_HEADCOUNT, params={"min_headcount": n}))


def conditions():
    return call("get_conditions", TripIdIn(actor_id=seed.USER, trip_id=TRIP)).conditions


def raw(db_path, sql, *params):
    with sqlite3.connect(db_path) as conn:
        return conn.execute(sql, params).fetchall()


def snapshot(db_path):
    with sqlite3.connect(db_path) as conn:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1,2").fetchall()
                for t in ("reservations", "attendances", "conditions", "wait_tasks", "reservation_history",
                          "action_records", "notifications")}


def web_text(question, actor=seed.USER):
    before = len(demo.state(actor)["messages"])
    conversation.respond(actor, None, question)
    msgs = demo.state(actor)["messages"][before:]
    return [m["content"]["text"] for m in msgs if m["content"].get("sender") == "assistant"]


# =====================================================================================
# T12
# =====================================================================================
def test_T12_real_tools_db_calc_and_screen(team):
    out = set_reply(kst(12, 11, 11))  # 지수·사용자가 민수의 답변 예정 시각을 전달
    assert out.record.after["relayed"] is True and out.record.after["recorded_by"] == seed.USER

    # 1) DB 저장값
    row = raw(team, "SELECT payload FROM attendances WHERE trip_id=? AND user_id=?", TRIP, seed.MINSU)[0][0]
    assert '"expected_reply_at":"2026-12-11T11:00:00+09:00"' in row and '"status":"pending"' in row
    assert [a.status for a in call("get_attendance", TripIdIn(actor_id=seed.USER, trip_id=TRIP)).attendances
            if a.status == AttendanceStatus.YES] == [AttendanceStatus.YES] * 2

    # 2) 계산 결과
    r01 = decisions("R01")
    assert r01["keep"].status == "keepable"
    assert (r01["add_person"].last_wait_at, r01["add_person"].deadline_at) == (kst(12, 11, 14, 30), kst(12, 11, 15))
    assert (r01["cancel"].last_wait_at, r01["cancel"].deadline_at) == (kst(12, 10, 17, 30), kst(12, 10, 18))
    r02 = decisions("R02")
    assert r02["keep"].status == "reply_time_adjust"
    assert (r02["keep"].last_wait_at, r02["keep"].deadline_at) == (kst(12, 10, 17, 30), kst(12, 10, 18))

    # 3) 화면 문구: 날짜가 있어도 판정이 함께 나온다
    lines = web_text("제주 숙소 언제까지 기다려?")[0].splitlines()
    assert any(l.startswith("예약 유지") and "유지 가능" in l for l in lines)
    assert any(l.startswith("인원 추가") and "기다려도 됨" in l and "12/11 14:30" in l and "12/11 15:00" in l
               for l in lines)
    exp = web_text("제주 체험 언제까지 기다려?")[0].splitlines()
    assert any(l.startswith("예약 유지") and "답변 시각 조정 필요" in l and "12/10 17:30" in l for l in exp)


def test_T12_reply_time_17_00_flips_only_experience(team):
    set_reply(kst(12, 11, 11))
    set_reply(kst(12, 10, 17))
    r02 = decisions("R02")["keep"]
    assert r02.status == "wait_ok"
    assert r02.last_wait_at == kst(12, 10, 17, 30)
    r01 = decisions("R01")
    assert r01["keep"].status == "keepable"  # 숙소 판단은 유지
    assert r01["add_person"].last_wait_at == kst(12, 11, 14, 30)
    assert "답변 시각 조정 필요" not in "\n".join(web_text("제주 체험 언제까지 기다려?"))
    assert "답변을 기다려도 됨" in "\n".join(web_text("제주 체험 마감 알려줘"))


def test_T12_minsu_can_set_own_reply_time_and_stranger_cannot(team):
    set_reply(kst(12, 11, 11), actor=seed.MINSU)
    assert decisions("R02")["keep"].status == "reply_time_adjust"
    denied = call("record_attendance", RecordAttendanceIn(
        actor_id=seed.COLLEAGUE, trip_id=TRIP, user_id=seed.MINSU, status=AttendanceStatus.PENDING,
        expected_reply_at=kst(12, 10, 17)))
    assert not denied.ok and denied.error_code == ErrorCode.PERMISSION_DENIED
    assert decisions("R02")["keep"].status == "reply_time_adjust"  # 변하지 않음


# =====================================================================================
# T13
# =====================================================================================
def test_T13_trip_min_headcount_follows_latest_value(team):
    set_reply(kst(12, 11, 11))
    assert decisions("R01")["keep"].status == "keepable"
    set_min(3)
    keep = decisions("R01")["keep"]
    assert keep.status == "reply_time_adjust" and keep.depends_on == [seed.MINSU]
    assert keep.last_wait_at == kst(12, 10, 17, 30)  # 오늘 17:30 전 결정 필요
    assert "wait_ok" != keep.status
    assert "답변 시각 조정 필요" in "\n".join(web_text("제주 숙소 언제까지 기다려?"))

    set_min(2)  # 3 -> 2: 이전 값 3이 남아 있으면 안 된다
    assert decisions("R01")["keep"].status == "keepable"
    mins = [c for c in conditions() if c.kind == ConditionKind.MIN_HEADCOUNT]
    assert [c.params for c in mins] == [{"min_headcount": 2}]
    assert len(raw(team, "SELECT id FROM conditions")) == len(conditions())


def test_T13_vendor_minimum_and_required_person_are_preserved(team):
    # 체험(R02)의 업체 최소 3명은 여행 조건을 2로 낮춰도 유지된다
    set_min(3)
    set_min(2)
    assert get_data_source().get_reservation("R02").min_participants == 3
    set_reply(kst(12, 11, 11))
    assert decisions("R02")["keep"].status == "reply_time_adjust"  # 확정 2 + 미정 1 = 3 >= 업체 최소 3

    # 별도 필수 참석자 조건
    call("set_condition", SetConditionIn(actor_id=seed.USER, room_id="G01", trip_id=TRIP,
                                         kind=ConditionKind.REQUIRED_PERSON, params={"user_id": seed.MINSU}))
    assert decisions("R01")["keep"].depends_on == [seed.MINSU]
    for n in (3, 2, 3, 2):  # 최소 인원을 바꿔도 필수 참석자 조건은 남는다
        set_min(n)
    kinds = sorted(c.kind.value for c in conditions())
    assert kinds == ["min_headcount", "required_person"]
    assert decisions("R01")["keep"].status == "reply_time_adjust"  # 필수 참석자 때문에 여전히 민수에 의존
    # 같은 필수 참석자를 다시 저장해도 중복 행이 생기지 않는다
    call("set_condition", SetConditionIn(actor_id=seed.USER, room_id="G01", trip_id=TRIP,
                                         kind=ConditionKind.REQUIRED_PERSON, params={"user_id": seed.MINSU}))
    assert sorted(c.kind.value for c in conditions()) == ["min_headcount", "required_person"]


def test_T13_invalid_or_unauthorized_condition_is_rejected(team):
    before = conditions()
    bad = call("set_condition", SetConditionIn(actor_id=seed.USER, room_id="G01", trip_id=TRIP,
                                               kind=ConditionKind.MIN_HEADCOUNT, params={"min_headcount": "많이"}))
    assert not bad.ok and bad.error_code == ErrorCode.INVALID_INPUT
    zero = set_min(0)
    assert not zero.ok
    denied = set_min(5, actor=seed.COLLEAGUE)
    assert not denied.ok and denied.error_code == ErrorCode.PERMISSION_DENIED
    assert [c.model_dump() for c in conditions()] == [c.model_dump() for c in before]
    assert decisions("R02")["keep"].status in {"reply_time_adjust", "wait_ok", "condition_unmet"}


# =====================================================================================
# T11 / T14 / T15 / T16 / T18 — DB 경로에서 실행
# =====================================================================================
def test_T11_minsu_confirms_through_store(team):
    out = call("record_attendance", RecordAttendanceIn(
        actor_id=seed.MINSU, trip_id=TRIP, user_id=seed.MINSU, status=AttendanceStatus.YES))
    assert out.ok
    rows = call("get_attendance", TripIdIn(actor_id=seed.USER, trip_id=TRIP)).attendances
    assert sum(a.status == AttendanceStatus.YES for a in rows) == 3
    r01 = call("get_reservation", ReservationIdIn(actor_id=seed.USER, reservation_id="R01")).reservation
    assert r01.party_size == 2  # 업체 예약 인원은 그대로
    impact = call("calc_impact", ReservationIdIn(actor_id=seed.USER, reservation_id="R01"))
    assert impact.headcount_yes == 3 and impact.headcount_pending == 0
    # 대리 확정은 불가
    fake = call("record_attendance", RecordAttendanceIn(
        actor_id=seed.JISU, trip_id=TRIP, user_id=seed.MINSU, status=AttendanceStatus.NO))
    assert not fake.ok
    # 다음 행동 안내: 3명 확정, 업체 2명 → 인원 추가 확인 문구
    from web import next_actions
    notes = next_actions.suggestions(seed.USER, None, "R01")["notes"]
    assert any("1명 추가" in n for n in notes), notes


def test_T14_compare_is_read_only_on_real_db(team):
    before = snapshot(team)
    out = call("compare_options", CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=[
        OptionSpec(kind=OptionKind.CANCEL_NOW),
        OptionSpec(kind=OptionKind.CANCEL_AT, at=kst(12, 11, 11)),
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=2),
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3)]))
    assert out.ok, out.error
    fees = [r.fee_krw for r in out.results]
    assert fees[:2] == [0, 30000]
    assert (out.results[2].total_krw, out.results[2].per_person_krw) == (240000, 120000)
    assert (out.results[3].total_krw, out.results[3].per_person_krw) == (270000, 90000)
    assert snapshot(team) == before  # 예약·참석·조건·대기 작업·이력 변화 없음
    assert clock.now() == seed.BASE_TIME


def test_T15_boundaries_on_real_db(team):
    def cancel():
        return decisions("R02", room="G01")["cancel"]
    clock.set_now(datetime(2026, 12, 10, 17, 29, 59, tzinfo=KST))
    assert cancel().status == "open" and cancel().last_wait_at == kst(12, 10, 17, 30)
    clock.set_now(kst(12, 10, 17, 30))
    assert cancel().status == "recommended_reached" and cancel().deadline_at == kst(12, 10, 18)
    clock.set_now(kst(12, 10, 18))  # 무료 취소 종료 -> 다음 구간(수수료 20,000원, 12/11 18:00 까지)
    assert cancel().deadline_at == kst(12, 11, 18)
    assert call("calc_cost", CostIn(actor_id=seed.JISU, room_id="G01", reservation_id="R02")).fee_krw == 20000


def test_T15_buffer_15_minutes_through_tool(team):
    out = call("set_buffer_minutes", SetBufferIn(actor_id=seed.USER, room_id="G01", buffer_minutes=15))
    assert out.ok and out.record.before == {"buffer_minutes": 30} and out.buffer_minutes == 15
    assert raw(team, "SELECT value FROM settings WHERE key='buffer_minutes'") == [("15",)]
    cancel = decisions("R02", room="G01")["cancel"]
    assert cancel.last_wait_at == kst(12, 10, 17, 45) and cancel.deadline_at == kst(12, 10, 18)  # 실제 마감 불변
    assert call("calc_last_wait", LastWaitIn(actor_id=seed.USER, room_id="G01", reservation_id="R02")).buffer_minutes == 15
    clock.set_now(kst(12, 10, 17, 45))
    assert decisions("R02", room="G01")["cancel"].status == "recommended_reached"
    # 권한 없는 사용자·잘못된 값은 거절, 값은 유지
    assert not call("set_buffer_minutes", SetBufferIn(actor_id=seed.COLLEAGUE, room_id="G01", buffer_minutes=5)).ok
    assert not call("set_buffer_minutes", SetBufferIn(actor_id="u_unknown", buffer_minutes=5)).ok
    assert raw(team, "SELECT value FROM settings WHERE key='buffer_minutes'") == [("15",)]
    with pytest.raises(Exception):
        SetBufferIn(actor_id=seed.USER, buffer_minutes=-1)
    db.reset_to_seed()  # 테스트 초기화: 30분으로 복원
    clock.set_now(seed.BASE_TIME)
    assert decisions("R02", room="G01")["cancel"].last_wait_at == kst(12, 10, 17, 30)


def test_T15_buffer_per_trip_through_tool(team):
    """여행별 값은 그 여행에만, 값이 없는 여행은 전역 기본값. 기존(trip_id 없음) 호출은 전역 기본값을 바꾼다."""
    out = call("set_buffer_minutes", SetBufferIn(actor_id=seed.USER, room_id="G01", trip_id=seed.TRIP_JEJU, buffer_minutes=15))
    assert out.ok and out.trip_id == seed.TRIP_JEJU and out.record.before == {"buffer_minutes": 30, "trip_id": seed.TRIP_JEJU}
    assert out.record.basis and out.record.basis[0].result == "15분"
    assert raw(team, "SELECT key, value FROM settings") == [("buffer_minutes:TRIP_JEJU", "15")]
    cancel = decisions("R02", room="G01")["cancel"]
    assert cancel.last_wait_at == kst(12, 10, 17, 45) and cancel.deadline_at == kst(12, 10, 18)
    # 전역 기본값을 바꿔도 여행별 값이 우선, 값 없는 여행은 전역값을 따른다
    assert call("set_buffer_minutes", SetBufferIn(actor_id=seed.USER, buffer_minutes=10)).ok
    assert get_data_source().buffer_for(seed.TRIP_JEJU) == 15 and get_data_source().buffer_for(seed.TRIP_BUSAN) == 10
    assert decisions("R02", room="G01")["cancel"].last_wait_at == kst(12, 10, 17, 45)
    clock.set_now(kst(12, 10, 17, 45))
    assert decisions("R02", room="G01")["cancel"].status == "recommended_reached"
    # 권한 없는 사용자(그 여행의 예약을 볼 수 없음)·없는 여행은 거절하고 값 유지
    assert not call("set_buffer_minutes", SetBufferIn(actor_id=seed.COLLEAGUE, room_id="G01", trip_id=seed.TRIP_JEJU, buffer_minutes=5)).ok
    assert not call("set_buffer_minutes", SetBufferIn(actor_id=seed.USER, trip_id="TRIP_NONE", buffer_minutes=5)).ok
    assert get_data_source().buffer_for(seed.TRIP_JEJU) == 15
    db.reset_to_seed()  # 테스트 초기화: 여행별 값도 제거
    clock.set_now(seed.BASE_TIME)
    assert decisions("R02", room="G01")["cancel"].last_wait_at == kst(12, 10, 17, 30)


def test_T16_uncertain_conditions_on_real_db(team):
    # 인원 추가 조건을 '잔여 수량이 있을 때 가능'으로 정정 (저장 도구 사용)
    # model_copy(update=...) 는 값을 검증하지 않으므로 changes 에는 Policy 모델을 넣는다(dict 는 직렬화 경고).
    current = get_data_source().get_reservation("R01").policy
    policy = current.model_copy(update={"add_person": current.add_person.model_copy(
        update={"requires_availability": True})})
    out = call("correct_reservation", CorrectReservationIn(
        actor_id=seed.USER, reservation_id="R01", changes={"policy": policy},
        source=Source(kind=SourceKind.MANUAL, ref="test", evidence="잔여 수량이 있을 때 가능")))
    assert out.ok, out.error
    set_reply(kst(12, 11, 11))
    add = decisions("R01")["add_person"]
    assert add.status == "missing_info" and add.missing_info  # 인원 추가를 보장하지 않는다
    assert "확인 필요" in "\n".join(web_text("제주 숙소 언제까지 기다려?"))


def test_T18_related_reservations_only_same_trip(team):
    moved = call("move_reservation", MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01"))
    assert moved.ok and moved.reservation.location.room_id == "G01"
    set_reply(kst(12, 11, 11))  # "민수 답이 내일 오전 11시로 늦어졌어."
    before = {r: raw(team, "SELECT payload FROM reservations WHERE id=?", r) for r in ("R04", "R05")}
    out = call("calc_impact", ReservationIdIn(actor_id=seed.USER, room_id="G01", reservation_id="R01"))
    assert out.ok, out.error
    assert out.affected_reservation_ids == ["R01", "R02", "R03"]
    assert "R01 제주 숙소: 유지 가능" in out.recommendation
    assert "R02 제주 체험: 답변 시각 조정 필요" in out.recommendation
    assert "R04" not in out.recommendation and "R05" not in out.recommendation
    assert {r: raw(team, "SELECT payload FROM reservations WHERE id=?", r) for r in ("R04", "R05")} == before
    # 같은 방의 다른 여행(강릉) 예약이 같은 방에 있어도 묶이지 않는다: R05 를 제주방에서 조회 불가 + 다른 trip
    r05 = get_data_source().get_reservation("R05")
    assert r05.trip_id != TRIP


# =====================================================================================
# T23 / T24 — 실제 lookup_travel_time 경로 (fake lookup 아님)
# =====================================================================================
def _travel(arrival, actor=seed.USER, origin="제주공항", room=None):
    return call("calc_travel_feasibility", TravelFeasibilityIn(
        actor_id=actor, room_id=room, reservation_id="R03", origin=origin, arrival_at=arrival))


def test_T23_real_lookup_path(team):
    assert get_data_source().travel_lookup is None  # 기본 경로 = chat.lookup_travel_time
    ok = _travel(kst(12, 20, 17))
    assert ok.ok and ok.feasible is True and ok.expected_arrival == kst(12, 20, 17, 50)
    late = _travel(kst(12, 20, 18))
    assert late.expected_arrival == kst(12, 20, 18, 50) and late.feasible is False and late.margin_minutes == -10
    assert late.arrival_deadline == kst(12, 20, 18, 40)
    assert late.travel_source.kind == SourceKind.TEST_RESPONSE and late.travel_source.evidence == "테스트 응답"
    assert late.record.after["real_api"] is False and late.record.after["travel_minutes"] == 40
    assert any("시간 변경" in s for s in late.record.after["suggestions"])


def test_T24_real_lookup_errors_are_not_zero_minutes(team, monkeypatch):
    other = _travel(kst(12, 20, 17), origin="김포공항")  # 지정 경로 아님
    assert not other.ok and other.feasible is None and other.expected_arrival is None and other.missing_info
    denied = _travel(kst(12, 20, 17), actor=seed.COLLEAGUE)  # 접근 불가 예약
    assert not denied.ok and denied.feasible is None
    # 저장 도구로 허용 도착 시각을 지운다
    fixed = call("correct_reservation", CorrectReservationIn(
        actor_id=seed.USER, room_id="G01", reservation_id="R03", changes={"arrival_deadline": None},
        source=Source(kind=SourceKind.MANUAL, ref="test", evidence="허용 도착 시각 삭제")))
    assert fixed.ok, fixed.error
    gone = _travel(kst(12, 20, 17))
    assert not gone.ok and gone.feasible is None and any("허용 도착 시각" in m for m in gone.missing_info)
    # 이동 도구 자체가 예외
    from mcp_server.chat import tools as chat_tools

    def boom(args):
        raise RuntimeError("이동 도구 오류")
    monkeypatch.setattr(chat_tools, "lookup_travel_time", boom)
    broken = _travel(kst(12, 20, 17))
    assert not broken.ok and broken.feasible is None and broken.expected_arrival is None


# =====================================================================================
# T28 — 같은 초기 상태에서 반복, 입력을 바꾸면 결과가 바뀐다, 실제 도구 호출
# =====================================================================================
def _scenario():
    """T12·T14·T18·T23 을 실제 도구로 실행하고 날짜·금액·판정을 모은다."""
    CALLS.clear()
    set_reply(kst(12, 11, 11))
    d1, d2 = decisions("R01"), decisions("R02")
    cmp = call("compare_options", CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=[
        OptionSpec(kind=OptionKind.CANCEL_NOW), OptionSpec(kind=OptionKind.CANCEL_AT, at=kst(12, 11, 11)),
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=2),
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3)]))
    call("move_reservation", MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01"))
    imp = call("calc_impact", ReservationIdIn(actor_id=seed.USER, room_id="G01", reservation_id="R01"))
    trav = [_travel(kst(12, 20, 17)), _travel(kst(12, 20, 18))]
    return {
        "R01": {k: (v.status, v.last_wait_at, v.deadline_at) for k, v in d1.items()},
        "R02": {k: (v.status, v.last_wait_at, v.deadline_at) for k, v in d2.items()},
        "cmp": [(r.fee_krw, r.total_krw, r.per_person_krw) for r in cmp.results],
        "impact": (imp.affected_reservation_ids, imp.recommendation),
        "travel": [(t.expected_arrival, t.feasible, t.margin_minutes) for t in trav],
    }, list(CALLS)


def test_T28_repeat_is_identical_and_uses_real_tools(tmp_path, monkeypatch):
    results = []
    for i in range(2):
        previous_path, previous_source = db._path, get_data_source()
        db.init_db(str(tmp_path / f"run{i}.sqlite"))
        db.reset_to_seed()
        monkeypatch.setattr(demo, "store_mode", "team")
        clock.set_now(seed.BASE_TIME)
        try:
            results.append(_scenario())
        finally:
            clock.reset()
            db._path = previous_path
            set_data_source(previous_source)
    (a, calls_a), (b, calls_b) = results
    assert a == b and calls_a == calls_b
    # 필요한 조회·저장·계산 도구가 실제로 호출됐다
    assert {"record_attendance", "calc_last_wait", "compare_options", "move_reservation", "calc_impact",
            "calc_travel_feasibility"} <= set(calls_a)
    assert a["R01"]["add_person"][1:] == (kst(12, 11, 14, 30), kst(12, 11, 15))
    assert [c[0] for c in a["cmp"][:2]] == [0, 30000]
    assert a["cmp"][2:] == [(0, 240000, 120000), (0, 270000, 90000)]
    assert [t[0] for t in a["travel"]] == [kst(12, 20, 17, 50), kst(12, 20, 18, 50)]


def test_T28_changing_input_changes_result(team):
    set_reply(kst(12, 11, 11))
    first = decisions("R02")["keep"].status
    set_reply(kst(12, 10, 17))
    second = decisions("R02")["keep"].status
    assert (first, second) == ("reply_time_adjust", "wait_ok")
    assert _travel(kst(12, 20, 17)).feasible != _travel(kst(12, 20, 18)).feasible
