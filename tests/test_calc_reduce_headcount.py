from datetime import timedelta

import pytest

from contracts import seed
from contracts.models import FeeTier, ReducePersonRule
from contracts.tool_specs import LastWaitIn, OptionKind, OptionSpec, ReservationIdIn
from mcp_server.calc.options import evaluate_option
from mcp_server.calc.tools import calc_impact, calc_last_wait
from tests.calc_support import ds, kst


@pytest.fixture
def lodging(ds):
    r = ds.get_reservation("R01")
    r.party_size = 4
    r.amount_krw = 200_003
    r.policy.reduce_person = ReducePersonRule(tiers=[
        FeeTier(deadline=kst(12, 11, 15), fee_percent=0.29),
        FeeTier(deadline=kst(12, 10, 18), fee_krw=1000),
    ])
    return r


def reduce_to_two(r, at):
    return evaluate_option(r, OptionSpec(kind=OptionKind.REDUCE_HEADCOUNT, headcount=2, at=at))


def deadline():
    out = calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id="R01"))
    return next(d for d in out.decisions if d.kind == "reduce_person")


def test_reduction_cost(lodging):
    result, missing = reduce_to_two(lodging, seed.BASE_TIME)
    assert not missing and result.note
    assert (result.fee_krw, result.total_krw, result.per_person_krw) == (2000, 102002, 51001)
    d = deadline()
    assert (d.deadline_at, d.last_wait_at) == (kst(12, 10, 18), kst(12, 10, 17, 30))


@pytest.mark.parametrize("absent,registered", [(True, True), (True, False), (False, False)])
def test_reduction_rule_missing(lodging, absent, registered):
    if absent:
        lodging.policy.reduce_person = None
    lodging.policy.reduce_person_registered = registered
    result, missing = reduce_to_two(lodging, seed.BASE_TIME)
    assert result is None and "규정 미확인" in missing[0]
    if not registered:
        d = deadline()
        assert d.status == "missing_info" and d.last_wait_at is None


def test_reduction_exact_boundary(lodging):
    from contracts import clock

    boundary = kst(12, 10, 18)
    assert reduce_to_two(lodging, boundary - timedelta(microseconds=1))[0].fee_krw == 2000
    result, missing = reduce_to_two(lodging, boundary)
    assert not missing and result.fee_krw == 290
    clock.set_now(boundary)
    assert deadline().deadline_at == kst(12, 11, 15)
    clock.set_now(kst(12, 11, 15))
    assert deadline().status == "passed"
    assert reduce_to_two(lodging, clock.now())[0] is None


def test_impact_order_and_trip_scope(ds, lodging):
    ds.get_reservation("R03").policy.reduce_person_registered = False
    other = lodging.model_copy(update={"id": "other", "trip_id": "different"})
    ds.reservations.append(other)
    out = calc_impact(ReservationIdIn(actor_id=seed.USER, reservation_id="R01"))
    rows = out.ordered_decisions
    assert {row.reservation_id for row in rows} == {"R01", "R02", "R03"}
    assert rows[0].reservation_id == "R02" and rows[0].last_wait_at == kst(12, 10, 17, 30)
    assert rows[-1].last_wait_at is None
    assert rows == sorted(rows, key=lambda row: (row.last_wait_at is None, row.last_wait_at))
    times = {(row.reservation_id, row.kind): row.last_wait_at for row in rows}
    assert times["R01", "add_person"] == kst(12, 11, 14, 30)
    assert times["R01", "reduce_person"] == kst(12, 10, 17, 30)
    expected = [(rid, d.kind) for rid in out.affected_reservation_ids
                for d in calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id=rid)).decisions]
    assert sorted((r.reservation_id, r.kind) for r in rows) == sorted(expected)
