"""이동 시간 기반 도착 가능성 (calc_travel_feasibility). 관련: T23, T24.

이동 시간을 0분으로 대체하거나 가능하다고 단정하지 않는다. 이동 시간·허용 도착 시각 중 하나라도
없거나 조회가 실패하면 feasible=None 과 확인할 항목을 돌려준다.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, List, Optional

from contracts import clock
from contracts.models import Reservation
from contracts.tool_specs import TravelTimeIn, TravelTimeOut


class TravelResult:
    def __init__(self) -> None:
        self.expected_arrival: Optional[datetime] = None
        self.arrival_deadline: Optional[datetime] = None
        self.margin_minutes: Optional[int] = None
        self.feasible: Optional[bool] = None
        self.missing_info: List[str] = []
        self.source = None
        self.real_api = False
        self.travel_minutes: Optional[int] = None
        self.extra_buffer_minutes = 0
        self.suggestions: List[str] = []
        self.reasoning: List[str] = []


def _default_lookup(args: TravelTimeIn) -> TravelTimeOut:
    from mcp_server.chat.tools import lookup_travel_time  # 지연 import: chat 담당 구현
    return lookup_travel_time(args)


def check_travel(r: Reservation, origin: str, arrival_at: datetime, actor_id: str,
                 lookup: Optional[Callable[[TravelTimeIn], TravelTimeOut]] = None) -> TravelResult:
    out = TravelResult()
    arrival_at = clock.to_kst(arrival_at)
    out.arrival_deadline = r.arrival_deadline
    if r.arrival_deadline is None:
        out.missing_info.append(f"{r.name}의 허용 도착 시각")
    if not origin.strip():
        out.missing_info.append("출발지")

    tt: Optional[TravelTimeOut] = None
    if origin.strip():
        try:
            tt = (lookup or _default_lookup)(TravelTimeIn(
                actor_id=actor_id, origin=origin, destination_reservation_id=r.id))
        except Exception as e:  # 도구 오류·미구현 모두 '정보 없음'으로 처리 (0분으로 대체 금지)
            out.reasoning.append(f"이동 시간 조회 실패: {type(e).__name__}")
    if tt is None or not tt.ok or tt.travel_minutes is None or tt.travel_minutes <= 0:
        if tt is not None and tt.ok and tt.travel_minutes is not None and tt.travel_minutes <= 0:
            out.reasoning.append("조회된 이동 시간이 0분 이하라 사용하지 않는다.")
        out.missing_info.append(f"{origin or '출발지'} → {r.name} 이동 시간")
    else:
        out.travel_minutes = tt.travel_minutes
        out.extra_buffer_minutes = tt.extra_buffer_minutes
        out.source = tt.source
        out.real_api = tt.real_api

    if out.missing_info:
        out.suggestions.append("부족한 정보를 확인한 뒤 다시 계산한다: " + ", ".join(out.missing_info))
        return out

    total = out.travel_minutes + out.extra_buffer_minutes  # type: ignore[operator]
    out.expected_arrival = arrival_at + timedelta(minutes=total)
    delta = r.arrival_deadline - out.expected_arrival  # type: ignore[operator]
    out.margin_minutes = int(delta.total_seconds() // 60)
    out.feasible = out.margin_minutes >= 0
    out.reasoning.append(
        f"{arrival_at.strftime('%H:%M')} 도착 + 이동 {out.travel_minutes}분 + 여유 {out.extra_buffer_minutes}분"
        f" = 예상 도착 {out.expected_arrival.strftime('%H:%M')}, 허용 {r.arrival_deadline.strftime('%H:%M')}.")
    if not out.feasible:
        out.reasoning.append(f"허용 시각을 {-out.margin_minutes}분 넘는다.")
        out.suggestions += [f"{r.name} 시간 변경 가능 여부를 업체에 확인한다.",
                            "허용 도착 시각 등 이용 조건을 확인한다."]
    return out
