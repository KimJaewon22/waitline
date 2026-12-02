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


# ---------- Codex 리뷰 회귀 ----------
def _r02_min2(ds):
    return ds.get_reservation("R02").model_copy(update={"min_participants": 2})


def _required(user_id):
    from contracts.models import Condition, ConditionKind
    return Condition(id="CR", trip_id="TRIP_JEJU", room_id="G01", kind=ConditionKind.REQUIRED_PERSON,
                     params={"user_id": user_id}, created_by=seed.USER)


def test_overdue_pending_reply_is_not_counted_as_on_time(ds):
    # 민수 예정 16:30 이 지난 16:45 인데 아직 PENDING: 정시 답변 가능성은 없다
    res = recommend_decision_time(ds.get_reservation("R02"), ds.trip_attendances("TRIP_JEJU"),
                                  ds.trip_conditions("TRIP_JEJU"), now=kst(12, 10, 16, 45),
                                  unnecessary_cancel_loss_krw=100_000)
    by_at = {c.at: c for c in res.candidates}
    assert by_at[kst(12, 10, 16, 45)].p_confirmed == 0 and by_at[kst(12, 10, 17, 30)].p_confirmed == 0
    assert by_at[kst(12, 11, 16, 30)].p_confirmed == pytest.approx(0.7)  # 늦은 답변 도착 후
    assert any("예정 시각이 지났" in x for x in res.reasoning)
    # 늦은 답변 시각까지 지났으면 도착을 알 수 없어 확정 불가
    res = recommend_decision_time(ds.get_reservation("R02"), ds.trip_attendances("TRIP_JEJU"),
                                  ds.trip_conditions("TRIP_JEJU"), now=kst(12, 11, 17, 0))
    assert all(c.p_confirmed == 0 for c in res.candidates)


def test_required_person_declined_blocks_sufficiency(ds):
    for a in ds.attendances:
        if a.user_id == seed.MINSU:
            a.status = a.status.__class__.NO
    conds = ds.trip_conditions("TRIP_JEJU")
    atts = ds.trip_attendances("TRIP_JEJU")
    r = _r02_min2(ds)
    base = recommend_decision_time(r, atts, conds, now=seed.BASE_TIME)
    assert base.best.p_confirmed == 1  # 필수 조건이 없으면 2명으로 충족
    res = recommend_decision_time(r, atts, conds + [_required(seed.MINSU)], now=seed.BASE_TIME)
    assert all(c.p_confirmed == 0 for c in res.candidates) and res.p_final_sufficient == 0


def test_required_person_pending_must_attend(ds):
    r = _r02_min2(ds)
    conds = ds.trip_conditions("TRIP_JEJU") + [_required(seed.MINSU)]
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), conds, now=seed.BASE_TIME)
    by_at = {c.at: c for c in res.candidates}
    assert by_at[seed.BASE_TIME].p_confirmed == 0  # 필수자 미응답이면 인원이 차도 확정 불가
    assert by_at[kst(12, 10, 16, 30)].p_confirmed == pytest.approx(0.49)
    assert res.p_final_sufficient == pytest.approx(0.7)
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU")
                                  + [_required("u_unknown")], now=seed.BASE_TIME)
    assert res.best is None and any("u_unknown" in m for m in res.missing_info)


def test_unknown_fee_returns_missing_info_not_typeerror(ds):
    r = ds.get_reservation("R02")
    tiers = [t.model_copy(update={"fee_krw": None}) if i == 1 else t for i, t in enumerate(r.policy.cancel)]
    r = r.model_copy(update={"policy": r.policy.model_copy(update={"cancel": tiers})})
    res = recommend_decision_time(r, ds.trip_attendances("TRIP_JEJU"), ds.trip_conditions("TRIP_JEJU"),
                                  now=seed.BASE_TIME)
    assert res.best is None and "취소 수수료 금액" in res.missing_info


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
