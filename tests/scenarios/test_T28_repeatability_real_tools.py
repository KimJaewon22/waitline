"""T28 / 전체 기능 — 반복 실행·실제 도구 사용 확인

[준비 및 사용자 입력]
동일 초기 데이터·기준 시각으로 시연 A(답변 예정 시각 기록·변경 → 대기 한도·영향 확인)와
시연 B(확인서 추출 → 누락 기한 보완 → 저장 → 제주방 이동)를 반복한다.

[기대 결과·통과 기준]
날짜·금액·판단 상태가 동일하다. 초기화 없이 연달아 두 번 실행해도 저장·이동이 오류 없이 끝나고,
예약이 중복 생성되지 않는다. 필요한 조회·계산·저장 도구가 실제 호출된다.

배포본(빌더)에는 test_ 도구가 없어 심사 중 채팅으로 초기화할 수 없다. 그래서 이 테스트는
노출된 MCP 도구만 쓰고, 중간에 DB 를 초기화하지도 않는다(시작할 때 새 DB 한 번뿐).
"""
from datetime import datetime
from pathlib import Path

import pytest

from contracts import clock, seed
from contracts.models import AttendanceStatus
from contracts.tool_specs import (CompleteDraftIn, ExtractIn, LastWaitIn, ListReservationsIn,
                                  MoveLocationIn, RecordAttendanceIn, ReservationIdIn, SaveReservationIn)
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.server import all_handlers, seed_if_empty
from mcp_server.store import db

H = all_handlers()
KST = clock.KST
TRIP = seed.TRIP_JEJU
U = seed.USER
ROOM = "G01"  # 제주 여행방
FREE = "2026-12-10T18:00:00+09:00"
SAMPLES = Path(__file__).parents[1] / "extract_samples"
MISSING_TEXT = (SAMPLES / "png_missing-free-cancellation-date.txt").read_text(encoding="utf-8")
CALLS: list = []


def kst(m, d, hh, mm=0):
    return datetime(2026, m, d, hh, mm, tzinfo=KST)


def call(name, args):
    out = H[name](args)
    CALLS.append(name)
    return out


@pytest.fixture
def fresh_server_db(tmp_path):
    """새 서버 DB: 서버가 켜질 때처럼 시드(4건, 12/10 16:00)를 넣는다. 이후 초기화는 하지 않는다."""
    previous_path, previous_source = db._path, get_data_source()
    db.init_db(str(tmp_path / "t28.sqlite"))
    assert seed_if_empty() is True
    clock.set_now(seed.BASE_TIME)
    CALLS.clear()
    try:
        yield
    finally:
        clock.reset()
        db._path = previous_path
        set_data_source(previous_source)


def set_reply(at):
    out = call("record_attendance", RecordAttendanceIn(
        actor_id=U, trip_id=TRIP, user_id=seed.MINSU, status=AttendanceStatus.PENDING, expected_reply_at=at))
    assert out.ok, out.error


def last_wait(rid):
    out = call("calc_last_wait", LastWaitIn(actor_id=U, room_id=None, reservation_id=rid))
    assert out.ok, out.error
    return {d.kind: (d.status, d.last_wait_at, d.deadline_at) for d in out.decisions}


def impact(rid):
    out = call("calc_impact", ReservationIdIn(actor_id=U, room_id=ROOM, reservation_id=rid))
    assert out.ok, out.error
    return out


def count():
    out = call("list_reservations", ListReservationsIn(actor_id=U))
    assert out.ok, out.error
    return len(out.reservations)


def demo_a():
    """시연 A: 민수 답변 예정을 오늘 16:30 → 내일 11:00 으로 바꾸며 체험(R02) 판단을 확인한다."""
    set_reply(kst(12, 10, 16, 30))
    early = last_wait("R02")["keep"]
    set_reply(kst(12, 11, 11))
    late = last_wait("R02")["keep"]
    imp = impact("R02")
    return {"early": early, "late": late, "impact": (imp.conditions_met, imp.headcount_yes, imp.headcount_pending,
                                                      sorted(imp.affected_reservation_ids))}


def demo_b():
    """시연 B: 확인서 텍스트 추출 → 누락 기한 보완 → 저장 → 제주방 이동. 오류 없이 끝나야 한다."""
    out = call("extract_reservation", ExtractIn(actor_id=U, text=MISSING_TEXT, text_origin="user_text",
                                                conversation_id="demo"))
    assert out.ok and out.draft_id and out.missing_fields == ["policy.cancel"]
    done = call("complete_draft", CompleteDraftIn(
        actor_id=U, draft_id=out.draft_id, answers={"policy.cancel.free_deadline": FREE},
        evidence="무료 취소는 12월 10일 18시까지예요", conversation_id="demo"))
    assert done.ok and done.ready_to_save, done.error
    assert "[확인 필요] policy.cancel" not in done.reservation_draft.source.evidence  # 보완한 항목의 낡은 표시는 지운다
    saved = call("save_reservation", SaveReservationIn(actor_id=U, draft_id=out.draft_id))
    assert saved.ok, (saved.error_code, saved.error)
    rid = saved.reservation.id
    moved = call("move_reservation", MoveLocationIn(actor_id=U, reservation_id=rid, to_room_id=ROOM))
    assert moved.ok, (moved.error_code, moved.error)
    assert moved.reservation.location.room_id == ROOM
    return rid, saved


def stay_judgement(rid):
    """저장한 숙소: 인원 추가는 14:30 까지 기다릴 수 있다."""
    return last_wait(rid)["add_person"]


def test_T28_demo_a_and_b_twice_without_reset(fresh_server_db):
    assert count() == 4  # 새 DB: 시드 4건

    runs = []
    for _ in range(2):  # 초기화 없이 연달아 두 번
        a = demo_a()
        rid, saved = demo_b()
        runs.append({"a": a, "rid": rid, "stay": stay_judgement(rid), "stay_impact": impact(rid).conditions_met,
                     "deduplicated": saved.deduplicated, "count": count()})

    first, second = runs
    # 판단은 두 번 모두 같다 (날짜·금액·판단 상태)
    assert second["a"]["early"] == first["a"]["early"] and second["a"]["late"] == first["a"]["late"]
    # 영향 범위: 첫 실행의 시연 A 때는 숙소가 아직 없다. 두 번째부터는 제주방의 숙소가 함께 나온다(조건·인원 판단은 같다).
    rid = first["rid"]
    assert first["a"]["impact"][:3] == second["a"]["impact"][:3] == (True, 2, 1)
    assert first["a"]["impact"][3] == ["R02", "R03"]
    assert second["a"]["impact"][3] == sorted(["R02", "R03", rid])
    assert second["rid"] == first["rid"]  # 같은 확인서는 같은 예약
    assert second["stay"] == first["stay"]
    assert second["stay_impact"] == first["stay_impact"]
    # 체험은 17:30 전 결정, 숙소는 12/11 14:30 까지 대기 가능
    assert first["a"]["late"] == ("reply_time_adjust", kst(12, 10, 17, 30), kst(12, 10, 18))
    assert first["a"]["early"][0] == "wait_ok"  # 16:30 이면 기한(17:30) 전에 답이 온다
    assert first["stay"] == ("wait_ok", kst(12, 11, 14, 30), kst(12, 11, 15))
    # 중복 생성 없음: 시드 4건 + 저장한 숙소 1건
    assert first["count"] == second["count"] == 5
    assert (first["deduplicated"], second["deduplicated"]) == (False, True)
    # 실제 도구가 호출됐다 (정적 화면이 아니다)
    for name in ("record_attendance", "calc_last_wait", "calc_impact", "extract_reservation", "complete_draft",
                 "save_reservation", "move_reservation", "list_reservations"):
        assert CALLS.count(name) >= 2, name


def test_T28_resave_same_draft_and_move_to_same_room_are_not_errors(fresh_server_db):
    rid, _ = demo_b()
    again = call("move_reservation", MoveLocationIn(actor_id=U, reservation_id=rid, to_room_id=ROOM))
    assert again.ok and "이미" in again.message  # 이미 제주방에 있어도 오류가 아니다
    assert count() == 5


def test_T28_exposed_tools_have_no_test_or_debug_tool():
    names = {t.name for t in build_server_tools()}
    assert len(names) == 27
    assert not [n for n in names if n.startswith("test_") or "debug" in n]


def build_server_tools():
    from contracts.tool_specs import TOOL_SPECS
    return [t for t in TOOL_SPECS if t.exposed]
