"""T12 / F04·F05·F07 — 결정 항목별 기한 분리

[준비 및 사용자 입력]
민수의 답변 예정 시각을 12/11 11:00으로 바꾼다.

[기대 결과·통과 기준]
숙소는 2명만으로 유지 가능하다. 숙소 인원 추가 권장 시각은 **12/11 14:30**이다. 체험은 최소 인원이 부족하고 취소 권장 시각이 **12/10
17:30**이므로 답변 시각 조정 필요로 표시한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from contracts import seed
from contracts.tool_specs import LastWaitIn
from mcp_server.calc.deadlines import DecisionKind, DecisionStatus
from mcp_server.calc.tools import calc_last_wait, report_for
from tests.calc_support import ds, kst  # noqa: F401


def _set_minsu_reply(ds, at):
    for a in ds.attendances:
        if a.user_id == seed.MINSU:
            a.expected_reply_at = at


def test_T12_deadline_split_per_decision(ds):
    _set_minsu_reply(ds, kst(12, 11, 11, 0))

    r01 = report_for(ds.get_reservation("R01"), ds)
    # 숙소: 2명만으로 유지 가능. 결정 항목마다 기한이 다르다.
    assert r01.get(DecisionKind.KEEP).status == DecisionStatus.KEEPABLE
    add = r01.get(DecisionKind.ADD_PERSON)
    assert add.last_wait_at == kst(12, 11, 14, 30)  # 권장 시각
    assert add.deadline_at == kst(12, 11, 15, 0)  # 실제 마감은 분리
    assert add.status == DecisionStatus.WAIT_OK  # 민수 답변(11:00)이 권장 시각 이전
    cancel = r01.get(DecisionKind.CANCEL)
    assert (cancel.deadline_at, cancel.last_wait_at) == (kst(12, 10, 18), kst(12, 10, 17, 30))
    # 가장 빠른 기한(취소 17:30)이 인원 추가 결정에 쓰이지 않았다
    assert add.last_wait_at != cancel.last_wait_at

    # 체험: 최소 3명인데 확정 2명 → 취소 권장 12/10 17:30, 민수 답이 늦어 시각 조정 필요
    keep = report_for(ds.get_reservation("R02"), ds).get(DecisionKind.KEEP)
    assert keep.status == DecisionStatus.REPLY_TIME_ADJUST
    assert keep.last_wait_at == kst(12, 10, 17, 30)
    assert keep.deadline_at == kst(12, 10, 18)
    assert keep.depends_on == [seed.MINSU]


def test_T12_handler_returns_split_in_record(ds):
    _set_minsu_reply(ds, kst(12, 11, 11, 0))
    out = calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id="R01"))
    assert out.ok and out.deadline_at != out.last_wait_at
    kinds = {d["kind"]: d for d in out.record.after["decisions"]}
    assert kinds["add_person"]["last_wait_at"].startswith("2026-12-11T14:30")


def test_T12_no_access_reveals_nothing(ds):
    out = calc_last_wait(LastWaitIn(actor_id=seed.COLLEAGUE, reservation_id="R01"))
    assert not out.ok and out.error_code.value == "permission_denied"
    assert out.last_wait_at is None and out.reasoning == []


def test_T12_add_person_needs_every_reply_time(ds):
    ds.attendances.append(ds.attendances[2].model_copy(update={"user_id": "u_x", "expected_reply_at": None}))
    _set_minsu_reply(ds, kst(12, 11, 11, 0))
    add = report_for(ds.get_reservation("R01"), ds).get(DecisionKind.ADD_PERSON)
    assert add.status == DecisionStatus.MISSING_INFO


def test_T12_stricter_min_headcount_wins(ds):
    ds.conditions[0].params["min_headcount"] = 4
    keep = report_for(ds.get_reservation("R02"), ds).get(DecisionKind.KEEP)
    assert keep.status == DecisionStatus.CONDITION_UNMET  # 확정 2 + 미정 1 < 4


def test_T12_group_room_scope(ds):
    out = calc_last_wait(LastWaitIn(actor_id=seed.USER, room_id="G01", reservation_id="R05"))
    assert not out.ok and out.error_code.value == "permission_denied"
    assert calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id="R05")).ok  # 개인 채팅은 전체


def test_T12_last_wait_output_has_decisions_field(ds):
    out = calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id="R01"))
    by = {d.kind: d for d in out.decisions}
    assert set(by) == {"cancel", "add_person", "keep"}
    assert by["add_person"].last_wait_at == kst(12, 11, 14, 30)
    assert by["cancel"].last_wait_at == out.last_wait_at == kst(12, 10, 17, 30)
