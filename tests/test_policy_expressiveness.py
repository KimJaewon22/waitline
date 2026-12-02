"""Policy 표현력(퍼센트·다단계 수수료)과 add_person_registered(미확인 vs 불가) 검사."""
import pytest
from pydantic import ValidationError

from contracts.models import FeeTier
from contracts.tool_specs import OptionKind, OptionSpec
from mcp_server.calc.deadlines import DecisionKind, DecisionStatus, fee_at
from mcp_server.calc.options import evaluate_option
from mcp_server.calc.tools import report_for
from tests.calc_support import ds, kst  # noqa: F401


def test_fee_tier_needs_exactly_one_fee_kind():
    with pytest.raises(ValidationError):
        FeeTier(deadline=kst(12, 10, 18))
    with pytest.raises(ValidationError):
        FeeTier(deadline=kst(12, 10, 18), fee_krw=1000, fee_percent=10)
    with pytest.raises(ValidationError):
        FeeTier(deadline=kst(12, 10, 18), fee_percent=101)
    assert FeeTier(deadline=kst(12, 10, 18), fee_krw=0).is_free
    assert FeeTier(deadline=kst(12, 10, 18), fee_percent=0).is_free


def test_percent_tiers_multistep_fee_and_current_decision(ds):
    r = ds.get_reservation("R01")  # 금액 240,000원
    r.policy.cancel = [FeeTier(deadline=kst(12, 10, 18), fee_percent=0),
                       FeeTier(deadline=kst(12, 15, 18), fee_percent=10),
                       FeeTier(deadline=kst(12, 18, 18), fee_percent=50)]
    assert fee_at(r, kst(12, 10, 17)) == 0
    assert fee_at(r, kst(12, 11, 9)) == 24_000
    assert fee_at(r, kst(12, 16, 9)) == 120_000
    assert fee_at(r, kst(12, 19, 9)) is None  # 마지막 구간 이후는 만들지 않는다
    cancel = report_for(r, ds, now=kst(12, 11, 9)).get(DecisionKind.CANCEL)
    assert cancel.current_fee_krw == 24_000 and cancel.deadline_at == kst(12, 15, 18)
    assert "10%" in cancel.reasoning[0]


def test_percent_tier_without_amount_is_missing_not_zero(ds):
    r = ds.get_reservation("R01")
    r.amount_krw = None
    r.policy.cancel = [FeeTier(deadline=kst(12, 15, 18), fee_percent=10)]
    assert fee_at(r, kst(12, 11, 9)) is None
    cancel = report_for(r, ds, now=kst(12, 11, 9)).get(DecisionKind.CANCEL)
    assert cancel.current_fee_krw is None and cancel.deadline_at == kst(12, 15, 18)
    assert cancel.missing_info == ["예약 금액 (비율 수수료 계산)"]
    res, miss = evaluate_option(r, OptionSpec(kind=OptionKind.CANCEL_AT, at=kst(12, 11, 9)), kst(12, 10, 16))
    assert res is None and miss == ["예약 금액 (비율 수수료 계산)"]


def test_percent_fee_in_compare_options(ds):
    r = ds.get_reservation("R01")
    r.policy.cancel = [FeeTier(deadline=kst(12, 15, 18), fee_percent=10)]
    res, miss = evaluate_option(r, OptionSpec(kind=OptionKind.CANCEL_NOW), kst(12, 10, 16))
    assert miss == [] and res.fee_krw == 24_000


def test_unread_add_person_is_unconfirmed_not_impossible(ds):
    r = ds.get_reservation("R01")
    r.policy.add_person = None
    r.policy.add_person_registered = False
    add = report_for(r, ds).get(DecisionKind.ADD_PERSON)
    assert add.status == DecisionStatus.MISSING_INFO and add.missing_info == ["인원 추가 규정"]
    assert add.deadline_at is None
    res, miss = evaluate_option(r, OptionSpec(kind=OptionKind.KEEP_WITH_HEADCOUNT, headcount=3), kst(12, 10, 16))
    assert res is None and "미확인" in miss[0]
    # 취소 규정은 읽었으므로 취소 계산은 막히지 않는다
    assert report_for(r, ds).get(DecisionKind.CANCEL).status != DecisionStatus.MISSING_INFO


def test_no_add_person_rule_by_design_has_no_decision(ds):
    r = ds.get_reservation("R02")  # 인원 추가 규정이 없는 예약
    assert r.policy.add_person_registered is True
    assert report_for(r, ds).get(DecisionKind.ADD_PERSON) is None


def test_percent_fee_has_no_float_error():
    assert FeeTier(deadline=kst(12, 10, 18), fee_percent=0.29).fee_for(50_000) == 145
    assert FeeTier(deadline=kst(12, 10, 18), fee_percent=33.3).fee_for(10_000) == 3330
    assert FeeTier(deadline=kst(12, 10, 18), fee_percent=10).fee_for(10_005) == 1000  # 원 미만 절사


def test_parse_event_preserves_add_person_registered_and_rate_class():
    from contracts.tool_specs import ParseEventIn
    from mcp_server.extract.tools import parse_event
    payload = {"external_ref": "X-1", "name": "행사", "use_date": "2026-12-20", "simulated": True,
               "policy": {"cancel": [{"deadline": "2026-12-10T18:00:00+09:00", "fee_percent": 0}],
                          "add_person_registered": False, "rate_class": "주말"}}
    out = parse_event(ParseEventIn(actor_id="u_user", event_id="E1", payload=payload))
    pol = out.reservation_draft.policy
    assert pol.add_person_registered is False and pol.rate_class == "주말"
    assert pol.cancel[0].is_free


def test_web_detail_treats_zero_percent_tier_as_free():
    import pathlib
    js = (pathlib.Path(__file__).resolve().parents[1] / "web" / "chat.js").read_text(encoding="utf-8")
    assert "fee_percent === 0" in js
