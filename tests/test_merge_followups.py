"""병합 후 연결 점검: 비율 수수료·종료 시각·여행별 여유 시간이 추천 도구와 .ics 에 반영되는지."""
from datetime import time

import pytest

from contracts import clock, seed
from contracts.models import FeeTier
from mcp_server.calc.timing import recommend_decision_time
from mcp_server.delivery import ics
from tests.calc_support import ds, kst  # noqa: F401
from tests.test_delivery_ics import unfold


def _percent_policy(r):
    tiers = [FeeTier(deadline=t.deadline, fee_percent=0 if t.fee_krw == 0 else 10) for t in r.policy.cancel]
    return r.model_copy(update={"policy": r.policy.model_copy(update={"cancel": tiers})})


def test_decision_time_handles_percent_tiers(ds):
    r = _percent_policy(ds.get_reservation("R02"))
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU"),
                                  now=seed.BASE_TIME, unnecessary_cancel_loss_krw=100_000)
    assert res.best is not None and not res.missing_info  # TypeError 없이 fee_for 로 계산


def test_decision_time_percent_without_amount_is_missing(ds):
    r = _percent_policy(ds.get_reservation("R02")).model_copy(update={"amount_krw": None})
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU"),
                                  now=seed.BASE_TIME)
    assert res.best is None and any("예약 금액" in m for m in res.missing_info)


def test_ics_uses_checkout_time_and_percent_free_tier():
    clock.set_now(seed.BASE_TIME)
    try:
        r = _percent_policy(seed.R01).model_copy(update={"use_time": time(15, 0), "use_end_time": time(11, 0)})
        lines = unfold(ics.build_calendar([r]))
    finally:
        clock.reset()
    use = lines[lines.index("UID:R01-use@be-xx-agent"):]
    start = next(l for l in use if l.startswith("DTSTART:"))[8:]
    end = next(l for l in use if l.startswith("DTEND:"))[6:]
    assert end > start and end != start  # 종료 시각이 1시간 고정이 아니라 체크아웃 시각을 따른다
    assert "UID:R01-cancel-deadline@be-xx-agent" in lines  # fee_percent=0 구간도 무료 마감으로 내보낸다


def test_ics_buffer_can_differ_per_reservation():
    clock.set_now(seed.BASE_TIME)
    try:
        lines = unfold(ics.build_calendar([seed.R01], buffer_minutes=lambda r: 45))
    finally:
        clock.reset()
    assert any("TRIGGER:-PT45M" in l for l in lines)
