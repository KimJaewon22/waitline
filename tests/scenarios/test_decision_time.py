"""최적 결정 시점 추천 — 수수료 구간 + 답변 지연 확률 모델 (읽기 전용)."""
import pytest

from contracts import clock, seed
from contracts.tool_specs import DecisionTimeIn, ErrorCode
from mcp_server.calc.timing import recommend_decision_time
from mcp_server.calc.tools import recommend_decision_time as tool
from tests.calc_support import ds, kst  # noqa: F401


def _run(ds, **kw):
    r = ds.get_reservation("R02")
    return recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU"),
                                   now=seed.BASE_TIME, **kw)


def test_free_cancel_now_is_best_without_loss(ds):
    res = _run(ds)  # 무료 구간에서는 기다릴 이유가 없다 (동률이면 더 이른 시각)
    assert res.best.at == seed.BASE_TIME and res.best.expected_cost_krw == 0
    assert res.assumptions["late_prob"] == 0.3 and res.assumptions["decline_prob"] == 0.3


def test_waiting_past_free_tier_when_unnecessary_cancel_is_costly(ds):
    res = _run(ds, unnecessary_cancel_loss_krw=100_000)
    by_at = {c.at: c for c in res.candidates}
    # 민수 답변 예정 16:30: 정시 답 70% x 참석 70% = 49% 확정
    assert by_at[kst(12, 10, 16, 30)].p_confirmed == pytest.approx(0.49)
    assert by_at[seed.BASE_TIME].expected_cost_krw == pytest.approx(70_000)
    assert by_at[kst(12, 10, 17, 30)].expected_cost_krw == pytest.approx(21_000)
    # 늦은 답변(24시간 뒤)까지 기다리면 수수료 20,000원 구간이지만 기대 비용이 가장 낮다
    assert res.best.at == kst(12, 11, 16, 30) and res.best.fee_krw == 20_000
    assert res.best.expected_cost_krw == pytest.approx(6_000)


def test_late_prob_zero_makes_reply_time_enough(ds):
    res = _run(ds, late_prob=0, unnecessary_cancel_loss_krw=100_000)
    assert res.best.at == kst(12, 10, 16, 30) and res.best.fee_krw == 0  # 답변 직후, 무료 구간 안
    assert res.best.p_confirmed == pytest.approx(0.7)


def test_missing_info_not_invented(ds):
    for a in ds.attendances:
        if a.user_id == seed.MINSU:
            a.expected_reply_at = None
    res = _run(ds)
    assert res.best is None and "미정 참석자 전원의 답변 예정 시각" in res.missing_info
    res = recommend_decision_time(ds.get_reservation("R04"), [], [], now=seed.BASE_TIME)  # 규정 미등록
    assert res.best is None and any("규정" in m for m in res.missing_info)


def test_no_candidates_after_last_tier(ds):
    clock.set_now(kst(12, 12, 9))
    r = ds.get_reservation("R02")
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU"))
    assert res.best is None and res.missing_info


def test_tool_read_only_and_permissions(ds):
    out = tool(DecisionTimeIn(actor_id=seed.JISU, room_id="G01", reservation_id="R02",
                              unnecessary_cancel_loss_krw=100_000))
    assert out.ok and out.recommended_at == kst(12, 11, 16, 30) and out.record.after["read_only"]
    assert out.assumptions["late_delay_minutes"] == 1440 and out.reasoning
    denied = tool(DecisionTimeIn(actor_id=seed.COLLEAGUE, reservation_id="R02"))
    assert not denied.ok and denied.error_code == ErrorCode.PERMISSION_DENIED
    miss = tool(DecisionTimeIn(actor_id=seed.USER, reservation_id="R04"))
    assert not miss.ok and miss.error_code == ErrorCode.MISSING_INFO
    with pytest.raises(Exception):
        DecisionTimeIn(actor_id=seed.USER, reservation_id="R02", late_prob=1.5)
