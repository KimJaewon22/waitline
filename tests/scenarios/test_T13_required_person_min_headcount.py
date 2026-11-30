"""T13 / F04·F05 — 필수 참석자·최소 인원 반영

[준비 및 사용자 입력]
T12 조건에서 “민수가 안 오면 숙소도 취소할 거야.” 또는 최소 인원을 3명으로 설정한다.

[기대 결과·통과 기준]
숙소 유지 여부도 민수의 답에 의존한다. 무료 취소 기준으로 오늘 **17:30 전 결정 필요**가 제시된다. 내일 11시까지 무료 취소를 유지하며 기다릴 수
있다고 답하지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
import pytest

from contracts import seed
from contracts.models import AttendanceStatus, Condition, ConditionKind
from mcp_server.calc.deadlines import DecisionKind, DecisionStatus
from mcp_server.calc.tools import report_for
from tests.calc_support import ds, kst  # noqa: F401


def _minsu_replies_tomorrow_11(ds):
    for a in ds.attendances:
        if a.user_id == seed.MINSU:
            a.expected_reply_at = kst(12, 11, 11, 0)


def _assert_decide_before_1730(ds):
    keep = report_for(ds.get_reservation("R01"), ds).get(DecisionKind.KEEP)
    assert keep.depends_on == [seed.MINSU]  # 숙소 유지도 민수의 답에 의존
    assert keep.last_wait_at == kst(12, 10, 17, 30)  # 무료 취소 기준 17:30 전 결정
    assert keep.deadline_at == kst(12, 10, 18, 0)
    # 내일 11시까지 무료 취소를 유지하며 기다릴 수 있다고 하지 않는다
    assert keep.status == DecisionStatus.REPLY_TIME_ADJUST
    assert keep.status != DecisionStatus.WAIT_OK
    assert keep.applied_tier.fee_krw == 0 and keep.reply_expected_at > keep.deadline_at


@pytest.mark.parametrize("kind", ["required_person", "min_headcount_3"])
def test_T13_keep_depends_on_minsu(ds, kind):
    _minsu_replies_tomorrow_11(ds)
    if kind == "required_person":  # "민수가 안 오면 숙소도 취소할 거야."
        ds.conditions.append(Condition(id="C02", trip_id=seed.TRIP_JEJU, room_id="G01",
                                       kind=ConditionKind.REQUIRED_PERSON,
                                       params={"user_id": seed.MINSU}, created_by=seed.USER))
    else:
        ds.conditions[0].params["min_headcount"] = 3
    _assert_decide_before_1730(ds)


def test_T13_required_person_declined_is_unmet(ds):
    ds.conditions.append(Condition(id="C02", trip_id=seed.TRIP_JEJU, kind=ConditionKind.REQUIRED_PERSON,
                                   params={"user_id": seed.MINSU}, created_by=seed.USER))
    next(a for a in ds.attendances if a.user_id == seed.MINSU).status = AttendanceStatus.NO
    keep = report_for(ds.get_reservation("R01"), ds).get(DecisionKind.KEEP)
    assert keep.status == DecisionStatus.CONDITION_UNMET


def test_T13_no_reply_time_is_missing_info(ds):
    ds.conditions[0].params["min_headcount"] = 3
    for a in ds.attendances:
        a.expected_reply_at = None
    keep = report_for(ds.get_reservation("R01"), ds).get(DecisionKind.KEEP)
    assert keep.status == DecisionStatus.MISSING_INFO and keep.missing_info
