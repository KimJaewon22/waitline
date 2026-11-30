"""T23 / F17 — 이동 시간 반영

[준비 및 사용자 입력]
R03에 대해 공항 도착 시각 17:00과 18:00을 각각 적용한다.

[기대 결과·통과 기준]
17:00 도착 시 식당 예상 도착 **17:50**, 18:00 도착 시 **18:50**이다. 후자는 허용 시각 18:40을 10분 넘는다고 알리고 식당
시간 변경·조건 확인을 제안한다. 40분의 출처를 테스트 응답으로 표시한다.

(출처: docs/scenario.md. 구현 전이므로 skip.)
"""
from contracts import seed
from contracts.models import Source, SourceKind
from contracts.tool_specs import TravelFeasibilityIn, TravelTimeIn, TravelTimeOut
from mcp_server.calc.tools import calc_travel_feasibility
from tests.calc_support import ds, kst  # noqa: F401

T = seed.TRAVEL_TEST


def fake_lookup(args: TravelTimeIn) -> TravelTimeOut:
    """chat.lookup_travel_time 의 계약대로 동작하는 테스트 대역: 지정 경로에만 고정 응답."""
    if args.origin == T["origin"] and args.destination_reservation_id == T["destination_reservation_id"]:
        return TravelTimeOut(
            travel_minutes=T["travel_minutes"], extra_buffer_minutes=T["extra_buffer_minutes"],
            source=Source(kind=SourceKind.TEST_RESPONSE, ref="travel-test", evidence="테스트 응답"))
    return TravelTimeOut(ok=False, error="지정 경로 아님", error_code="missing_info")


def _run(ds, arrival):
    ds.travel_lookup = fake_lookup
    return calc_travel_feasibility(TravelFeasibilityIn(
        actor_id=seed.USER, reservation_id="R03", origin="제주공항", arrival_at=arrival))


def test_T23_arrive_17_00_is_feasible(ds):
    out = _run(ds, kst(12, 20, 17, 0))
    assert out.ok and out.feasible is True
    assert out.expected_arrival == kst(12, 20, 17, 50)  # 17:00 + 40분 + 여유 10분
    assert out.arrival_deadline == kst(12, 20, 18, 40) and out.margin_minutes == 50


def test_T23_arrive_18_00_exceeds_by_10_minutes(ds):
    out = _run(ds, kst(12, 20, 18, 0))
    assert out.expected_arrival == kst(12, 20, 18, 50)
    assert out.feasible is False and out.margin_minutes == -10  # 허용 18:40 을 10분 초과
    sug = out.record.after["suggestions"]
    assert any("시간 변경" in s for s in sug) and any("조건" in s for s in sug)
    assert any("10분" in s for s in out.record.after["reasoning"])


def test_T23_source_is_marked_test_response(ds):
    out = _run(ds, kst(12, 20, 17, 0))
    assert out.travel_source.kind == SourceKind.TEST_RESPONSE
    assert out.travel_source.evidence == "테스트 응답"
    assert out.record.after["real_api"] is False and out.record.after["travel_minutes"] == 40
