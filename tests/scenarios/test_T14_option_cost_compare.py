"""T14 / F11 — 선택지 비용 비교

[준비 및 사용자 입력]
R01에 대해 “지금 취소, 내일 11시에 취소, 2명 진행, 3명 진행을 비교해줘.”

[기대 결과·통과 기준]
지금 취소 수수료 **0원**, 내일 취소 **30,000원**, 2명 진행 총 **240,000원·1인 120,000원**, 3명 진행 예상 총
**270,000원·1인 90,000원**이다. 비교로 실제 예약·결제·참석 상태가 바뀌지 않는다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from contracts import clock, seed
from contracts.tool_specs import (CompareOptionsIn, OptionKind, OptionSpec)
from mcp_server.calc.tools import compare_options
from tests.calc_support import ds, kst  # noqa: F401

OPTIONS = [
    OptionSpec(kind=OptionKind.CANCEL_NOW),
    OptionSpec(kind=OptionKind.CANCEL_AT, at=kst(12, 11, 11, 0)),
    OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=2),
    OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3),
]


def _snapshot(ds):
    return ([r.model_dump() for r in ds.reservations], [a.model_dump() for a in ds.attendances],
            [c.model_dump() for c in ds.conditions], clock.now())


def test_T14_option_cost_compare(ds):
    before = _snapshot(ds)
    out = compare_options(CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=OPTIONS))
    assert out.ok
    now, tomorrow, two, three = out.results
    assert now.fee_krw == 0
    assert tomorrow.fee_krw == 30_000
    assert (two.total_krw, two.per_person_krw) == (240_000, 120_000)
    assert (three.total_krw, three.per_person_krw) == (270_000, 90_000)
    assert _snapshot(ds) == before  # 예약·참석·조건·시각 불변
    assert out.record.after["read_only"] is True


def test_T14_missing_data_is_not_invented(ds):
    ds.get_reservation("R01").policy.add_person.requires_availability = True
    opts = [OptionSpec(kind=OptionKind.CANCEL_AT),  # at 없음
            OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3),  # 잔여 수량 필요
            OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=2)]
    out = compare_options(CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=opts))
    assert not out.ok and out.error_code.value == "missing_info"
    assert [r.option.headcount for r in out.results] == [2]  # 계산 가능한 것만
    assert "잔여 수량" in out.error and "취소 시각" in out.error


def test_T14_cancel_without_policy_is_missing(ds):
    out = compare_options(CompareOptionsIn(actor_id=seed.USER, reservation_id="R04",
                                           options=[OptionSpec(kind=OptionKind.CANCEL_NOW)]))
    assert not out.ok and out.results == []


def test_T14_no_access(ds):
    out = compare_options(CompareOptionsIn(actor_id=seed.COLLEAGUE, reservation_id="R01", options=OPTIONS))
    assert not out.ok and out.error_code.value == "permission_denied" and out.results == []


def test_T14_headcount_beyond_guaranteed_capacity_needs_confirmation(ds):
    out = compare_options(CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=[
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=4)]))  # 규정은 1명 추가까지
    assert not out.ok and out.results == [] and "추가 인원" in out.error


def test_T14_unknown_capacity_is_not_assumed(ds):
    ds.get_reservation("R01").policy.add_person.max_extra_persons = None
    out = compare_options(CompareOptionsIn(actor_id=seed.USER, reservation_id="R01", options=[
        OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3)]))
    assert not out.ok and "한도" in out.error


def test_T14_calc_cost_unknown_amounts_are_none_and_change_tiers(ds):
    from contracts.models import FeeTier
    from contracts.tool_specs import CostIn, CostOperation
    from mcp_server.calc.tools import calc_cost
    r03 = calc_cost(CostIn(actor_id=seed.USER, reservation_id="R03"))  # 금액·인원 없음
    assert r03.ok and r03.fee_krw == 0 and r03.refund_krw is None and r03.per_person_krw is None
    assert set(r03.record.after["unknown"]) == {"refund_krw", "per_person_krw"}
    ds.get_reservation("R01").policy.change = [FeeTier(deadline=kst(12, 11, 18), fee_krw=5_000)]
    ch = calc_cost(CostIn(actor_id=seed.USER, reservation_id="R01", operation=CostOperation.CHANGE))
    assert ch.fee_krw == 5_000 and ch.refund_krw == 235_000 and ch.per_person_krw == 120_000
    no = calc_cost(CostIn(actor_id=seed.USER, reservation_id="R02", operation=CostOperation.CHANGE))
    assert not no.ok and no.error_code.value == "missing_info"  # 변경 규정 없으면 취소 수수료로 대체하지 않는다
