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


# ---------- 여행별 처리 여유 시간 (전역 기본값 fallback) ----------
def test_T15_trip_buffer_overrides_global_default(ds):
    ds.set_buffer(15, seed.TRIP_JEJU)
    d = _cancel(ds, seed.BASE_TIME)
    assert d.buffer_minutes == 15 and d.last_wait_at == kst(12, 10, 17, 45)
    assert d.deadline_at == kst(12, 10, 18)  # 실제 마감은 그대로
    assert ds.buffer_for(seed.TRIP_BUSAN) == 30  # 다른 여행은 전역 기본값


def test_T15_trip_without_own_value_follows_global_default(ds):
    ds.set_buffer(20)  # 전역 기본값 변경
    assert _cancel(ds, seed.BASE_TIME).last_wait_at == kst(12, 10, 17, 40)
    ds.set_buffer(10, seed.TRIP_JEJU)  # 여행별 값이 우선
    assert _cancel(ds, seed.BASE_TIME).last_wait_at == kst(12, 10, 17, 50)
    ds.set_buffer(45)  # 전역을 또 바꿔도 여행별 값은 유지
    assert _cancel(ds, seed.BASE_TIME).last_wait_at == kst(12, 10, 17, 50)


def test_T15_trip_buffers_are_independent(ds):
    ds.set_buffer(15, seed.TRIP_JEJU)
    ds.set_buffer(45, seed.TRIP_BUSAN)
    r = ds.get_reservation("R02")
    assert report_for(r, ds).get(DecisionKind.CANCEL).last_wait_at == kst(12, 10, 17, 45)
    r.trip_id = seed.TRIP_BUSAN  # 같은 예약을 다른 여행 소속으로 보면 그 여행의 값을 쓴다
    assert report_for(r, ds).get(DecisionKind.CANCEL).last_wait_at == kst(12, 10, 17, 15)


def test_T15_trip_buffer_boundaries(ds):
    ds.set_buffer(15, seed.TRIP_JEJU)
    d = _cancel(ds, kst(12, 10, 17, 44, 59))
    assert not d.recommended_reached and d.status == DecisionStatus.OPEN
    d = _cancel(ds, kst(12, 10, 17, 45))
    assert d.recommended_reached and d.status == DecisionStatus.RECOMMENDED_REACHED
    d = _cancel(ds, kst(12, 10, 18, 0))
    assert d.applied_tier.fee_krw == 20_000


def test_T15_basis_is_recorded_for_calculations(ds):
    from contracts.tool_specs import LastWaitIn
    from mcp_server.calc.tools import calc_last_wait
    ds.set_buffer(15, seed.TRIP_JEJU)
    out = calc_last_wait(LastWaitIn(actor_id=seed.JISU, room_id="G01", reservation_id="R02"))
    cancel = next(s for s in out.record.basis if "취소" in s.title)
    assert "처리 여유 15분" in cancel.inputs and "권장 처리 시각 = 실제 마감 - 처리 여유" in cancel.rule
    assert "권장 12/10 17:45" in cancel.result and "마감 12/10 18:00" in cancel.result
    cost = calc_cost(CostIn(actor_id=seed.JISU, reservation_id="R02"))
    assert cost.record.basis and "수수료" in cost.record.basis[0].result
