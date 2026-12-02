"""calc 가 읽는 데이터 접근 계층 (읽기 전용).

store(팀원2)가 아직 구현되지 않아, calc 는 이 인터페이스만 본다. 기본 구현은 contracts.seed 의
깊은 복사본이며, store 가 준비되면 같은 메서드를 가진 객체를 set_data_source() 로 꽂는다.
calc 는 여기서 얻은 객체를 수정하지 않는다 (compare_options 읽기 전용, T14).
"""
from __future__ import annotations

import copy
from typing import Callable, List, Optional

from contracts import seed
from contracts.models import (Attendance, Condition, LocationKind, Reservation,
                              Room)
from contracts.tool_specs import TravelTimeIn, TravelTimeOut

DEFAULT_BUFFER_MINUTES = 30  # 처리 여유 시간 기본값 (사용자 변경 가능)


class InMemoryData:
    def __init__(self) -> None:
        self.reservations: List[Reservation] = copy.deepcopy(seed.RESERVATIONS)
        self.attendances: List[Attendance] = copy.deepcopy(seed.ATTENDANCES)
        self.conditions: List[Condition] = copy.deepcopy(seed.CONDITIONS)
        self.rooms: List[Room] = copy.deepcopy(seed.ROOMS)
        self.buffer_minutes: int = DEFAULT_BUFFER_MINUTES  # 전역 기본값
        self.trip_buffers: dict = {}  # 여행별 값 (없으면 전역 기본값)
        # 이동 시간 조회. 기본은 chat 의 lookup_travel_time (미구현이면 호출 시 예외 → 정보 부족 처리)
        self.travel_lookup: Optional[Callable[[TravelTimeIn], TravelTimeOut]] = None

    # --- 처리 여유 시간: 여행별 값 > 전역 기본값 ---
    def buffer_for(self, trip_id: Optional[str]) -> int:
        return self.trip_buffers.get(trip_id, self.buffer_minutes) if trip_id else self.buffer_minutes

    def set_buffer(self, minutes: int, trip_id: Optional[str] = None) -> None:
        if trip_id:
            self.trip_buffers[trip_id] = int(minutes)
        else:
            self.buffer_minutes = int(minutes)

    # --- 조회 ---
    def get_reservation(self, reservation_id: str) -> Optional[Reservation]:
        return next((r for r in self.reservations if r.id == reservation_id), None)

    def trip_reservations(self, trip_id: str) -> List[Reservation]:
        return [r for r in self.reservations if r.trip_id == trip_id]

    def trip_attendances(self, trip_id: str) -> List[Attendance]:
        return [a for a in self.attendances if a.trip_id == trip_id]

    def trip_conditions(self, trip_id: str) -> List[Condition]:
        return [c for c in self.conditions if c.trip_id == trip_id]

    def can_access(self, actor_id: str, reservation: Reservation) -> bool:
        loc = reservation.location
        if loc.kind in (LocationKind.PERSONAL, LocationKind.UNASSIGNED):
            return reservation.owner_id == actor_id
        room = next((r for r in self.rooms if r.id == loc.room_id), None)
        return room is not None and actor_id in room.member_ids


_source: Optional[object] = None


def get_data_source():
    global _source
    if _source is None:
        _source = InMemoryData()
    return _source


def set_data_source(source: Optional[object]) -> None:
    """None 이면 다음 조회 때 seed 기준 새 데이터로 초기화."""
    global _source
    _source = source


def reset() -> InMemoryData:
    set_data_source(InMemoryData())
    return get_data_source()  # type: ignore[return-value]
