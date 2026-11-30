"""T24 / F17·F02 — 이동 정보 오류

[준비 및 사용자 입력]
이동 도구 오류를 발생시키거나 식당의 허용 도착 시각을 지운다.

[기대 결과·통과 기준]
이동 시간을 0분으로 처리하거나 이용 가능하다고 단정하지 않는다. 부족한 정보와 확인할 항목을 표시한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from contracts import seed
from contracts.tool_specs import TravelFeasibilityIn, TravelTimeOut
from mcp_server.calc.tools import calc_travel_feasibility
from tests.calc_support import ds, kst  # noqa: F401
from tests.scenarios.test_T23_travel_time import fake_lookup


def _call(origin="제주공항"):
    return calc_travel_feasibility(TravelFeasibilityIn(
        actor_id=seed.USER, reservation_id="R03", origin=origin, arrival_at=kst(12, 20, 17, 0)))


def _assert_not_asserted(out):
    assert not out.ok and out.error_code.value == "missing_info"
    assert out.feasible is None  # 가능하다고 단정하지 않는다
    assert out.expected_arrival is None and out.margin_minutes is None  # 0분으로 계산하지 않는다
    assert out.missing_info


def test_T24_travel_tool_error(ds):
    def boom(args):
        raise RuntimeError("이동 도구 오류")
    ds.travel_lookup = boom
    out = _call()
    _assert_not_asserted(out)
    assert any("이동 시간" in m for m in out.missing_info)


def test_T24_travel_tool_returns_failure(ds):
    ds.travel_lookup = lambda a: TravelTimeOut(ok=False, error="오류", error_code="tool_failure")
    _assert_not_asserted(_call())


def test_T24_zero_minutes_is_not_used(ds):
    ds.travel_lookup = lambda a: TravelTimeOut(travel_minutes=0)
    _assert_not_asserted(_call())


def test_T24_arrival_deadline_removed(ds):
    ds.travel_lookup = fake_lookup
    ds.get_reservation("R03").arrival_deadline = None
    out = _call()
    _assert_not_asserted(out)
    assert any("허용 도착 시각" in m for m in out.missing_info)
    assert out.travel_source is not None  # 40분 자체는 조회됐지만 판단은 하지 않는다


def test_T24_other_route_is_not_reused(ds):
    ds.travel_lookup = fake_lookup
    out = _call(origin="김포공항")  # 테스트 응답은 제주공항 → R03 에만 적용
    _assert_not_asserted(out)
