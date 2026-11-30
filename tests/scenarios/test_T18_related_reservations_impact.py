"""T18 / F15 — 관련 예약 전체 영향

[준비 및 사용자 입력]
R01을 제주방으로 옮긴 상태에서 “민수 답이 내일 오전 11시로 늦어졌어.”

[기대 결과·통과 기준]
같은 제주 여행의 R01·R02·R03을 확인한다. R01은 유지 가능, R02는 답변 시각 조정 필요로 구분한다. 관계없는 부산·강릉 예약은 변경하지
않는다. 같은 방의 다른 여행 예약도 잘못 묶지 않는다.

(출처: docs/scenario.md.)
"""
from contracts import seed
from contracts.models import LocationKind, ManagedLocation, Reservation
from contracts.tool_specs import ReservationIdIn
from mcp_server.calc.impact import impact_related
from mcp_server.calc.tools import calc_impact
from tests.calc_support import ds, kst  # noqa: F401


def _setup(ds):
    ds.get_reservation("R01").location = ManagedLocation(kind=LocationKind.ROOM, room_id="G01")
    next(a for a in ds.attendances if a.user_id == seed.MINSU).expected_reply_at = kst(12, 11, 11, 0)


def test_T18_related_reservations_impact(ds):
    _setup(ds)
    before = [r.model_dump() for r in ds.reservations]
    out = calc_impact(ReservationIdIn(actor_id=seed.USER, reservation_id="R01"))
    assert out.ok
    assert out.affected_reservation_ids == ["R01", "R02", "R03"]  # 부산·강릉 제외
    assert (out.headcount_yes, out.headcount_pending) == (2, 1)
    assert out.conditions_met is True  # 최소 2명 조건은 확정 2명으로 충족

    imp = impact_related(ds.get_reservation("R01"), ds.reservations, ds.attendances, ds.conditions,
                         now=seed.BASE_TIME)
    outcome = {i.reservation_id: i.outcome for i in imp.items}
    assert outcome["R01"] == "유지 가능"
    assert outcome["R02"] == "답변 시각 조정 필요"
    assert "R01 제주 숙소: 유지 가능" in out.recommendation
    assert "R02 제주 체험: 답변 시각 조정 필요" in out.recommendation
    assert "R04" not in out.recommendation and "R05" not in out.recommendation
    assert [r.model_dump() for r in ds.reservations] == before  # 아무것도 변경하지 않음


def test_T18_same_room_other_trip_not_grouped(ds):
    _setup(ds)
    other = ds.get_reservation("R05").model_copy(
        update={"id": "R09", "location": ManagedLocation(kind=LocationKind.ROOM, room_id="G01")})
    ds.reservations.append(other)  # 같은 방(G01), 다른 여행(강릉)
    out = calc_impact(ReservationIdIn(actor_id=seed.USER, reservation_id="R01"))
    assert "R09" not in out.affected_reservation_ids


def test_T18_invisible_related_reservation_not_leaked(ds):
    _setup(ds)
    hidden = Reservation(**{**ds.get_reservation("R01").model_dump(), "id": "R10", "owner_id": seed.JISU,
                            "location": ManagedLocation(kind=LocationKind.PERSONAL)})
    ds.reservations.append(hidden)  # 같은 여행이지만 지수 개인 예약
    out = calc_impact(ReservationIdIn(actor_id=seed.USER, reservation_id="R01"))
    assert "R10" not in out.affected_reservation_ids and "R10" not in out.recommendation
