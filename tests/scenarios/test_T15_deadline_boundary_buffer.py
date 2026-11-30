"""T15 / F05·F07 — 마감 경계·여유 시간

[준비 및 사용자 입력]
R02 기준 시각을 17:29:59 → 17:30 → 18:00으로 변경한다. 여유 시간을 15분으로 바꾸는 경우도 초기화 후 시험한다.

[기대 결과·통과 기준]
17:30부터 권장 처리 시각 도달을 표시한다. 18:00에는 무료 취소가 종료되고 수수료 **20,000원**을 적용한다. 여유 시간 15분일 때 권장
시각은 **17:45**, 실제 마감은 계속 18:00이다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from contracts import clock, seed
from contracts.tool_specs import CostIn
from mcp_server.calc.deadlines import DecisionKind, DecisionStatus
from mcp_server.calc.tools import calc_cost, report_for
from tests.calc_support import ds, kst  # noqa: F401


def _cancel(ds, now):
    clock.set_now(now)
    return report_for(ds.get_reservation("R02"), ds).get(DecisionKind.CANCEL)


def test_T15_boundary_17_29_59_17_30_18_00(ds):
    d = _cancel(ds, kst(12, 10, 17, 29, 59))
    assert d.last_wait_at == kst(12, 10, 17, 30) and not d.recommended_reached
    assert d.status == DecisionStatus.OPEN

    d = _cancel(ds, kst(12, 10, 17, 30))
    assert d.recommended_reached and d.status == DecisionStatus.RECOMMENDED_REACHED
    assert d.deadline_at == kst(12, 10, 18)  # 실제 마감은 아직

    d = _cancel(ds, kst(12, 10, 18, 0))  # 무료 취소 종료, 다음 구간 적용
    assert d.applied_tier.fee_krw == 20_000 and d.current_fee_krw == 20_000
    assert d.deadline_at == kst(12, 11, 18)
    out = calc_cost(CostIn(actor_id=seed.JISU, reservation_id="R02"))  # at 기본 = clock.now()
    assert out.ok and out.fee_krw == 20_000


def test_T15_buffer_15_minutes(ds):
    ds.buffer_minutes = 15
    d = _cancel(ds, seed.BASE_TIME)
    assert d.last_wait_at == kst(12, 10, 17, 45)  # 권장 시각
    assert d.deadline_at == kst(12, 10, 18, 0)  # 실제 마감은 그대로
    assert d.buffer_minutes == 15


def test_T15_no_wait_after_cutoff_even_if_reply_is_early(ds):
    from contracts.tool_specs import CostIn  # noqa: F401
    for a in ds.attendances:
        if a.user_id == seed.MINSU:
            a.expected_reply_at = kst(12, 10, 16, 30)
    clock.set_now(kst(12, 11, 18, 30))  # 모든 취소 구간 종료 후
    keep = report_for(ds.get_reservation("R02"), ds).get(DecisionKind.KEEP)
    assert keep.status != DecisionStatus.WAIT_OK
