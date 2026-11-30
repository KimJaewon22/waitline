"""참석·조건 변경이 같은 여행 예약에 주는 영향 (impact_related). 관련: T11, T12, T13, T18.

같은 trip_id 의 예약만 묶는다(같은 방의 다른 여행·다른 방의 예약은 건드리지 않는다).
읽기 전용이며 예약별로 calc_deadlines 를 다시 계산한다.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel

from contracts.models import (Attendance, AttendanceStatus, Condition,
                              ConditionKind, Reservation)

from .deadlines import (DeadlineReport, DecisionKind, DecisionStatus,
                        calc_deadlines, required_person_ids)

_PHRASE = {
    DecisionStatus.KEEPABLE: "유지 가능",
    DecisionStatus.WAIT_OK: "답변을 기다려도 됨",
    DecisionStatus.REPLY_TIME_ADJUST: "답변 시각 조정 필요",
    DecisionStatus.CONDITION_UNMET: "진행 조건 미충족",
    DecisionStatus.MISSING_INFO: "확인 필요",
}


class ReservationImpact(BaseModel):
    reservation_id: str
    name: str
    outcome: str  # 사람이 읽는 판단 (유지 가능 / 답변 시각 조정 필요 ...)
    report: DeadlineReport


class TripImpact(BaseModel):
    conditions_met: Optional[bool]
    headcount_yes: int
    headcount_pending: int
    items: List[ReservationImpact]


def conditions_met(attendances: List[Attendance], conditions: List[Condition]) -> Optional[bool]:
    """False=충족 불가능, True=확정 응답만으로 충족, None=미정 답변 때문에 보류(또는 판단할 조건 없음)."""
    yes = sum(a.status == AttendanceStatus.YES for a in attendances)
    pending = sum(a.status == AttendanceStatus.PENDING for a in attendances)
    by_user = {a.user_id: a.status for a in attendances}
    verdicts: List[Optional[bool]] = []
    for c in conditions:
        if c.kind == ConditionKind.MIN_HEADCOUNT and "min_headcount" in c.params:
            n = int(c.params["min_headcount"])
            verdicts.append(True if yes >= n else (None if yes + pending >= n else False))
    for uid in required_person_ids(conditions):
        st = by_user.get(uid, AttendanceStatus.PENDING)
        verdicts.append(True if st == AttendanceStatus.YES else
                        False if st == AttendanceStatus.NO else None)
    if not verdicts:
        return None
    if any(v is False for v in verdicts):
        return False
    return None if any(v is None for v in verdicts) else True


def _outcome(report: DeadlineReport) -> str:
    keep = report.get(DecisionKind.KEEP)
    if keep is not None:
        return _PHRASE[keep.status]
    if report.get(DecisionKind.CANCEL).status == DecisionStatus.MISSING_INFO:
        return _PHRASE[DecisionStatus.MISSING_INFO]
    return "참석 변경과 무관"


def impact_related(origin: Reservation, trip_reservations: List[Reservation],
                   attendances: List[Attendance], conditions: List[Condition], *,
                   now: Optional[datetime] = None, buffer_minutes: int = 30) -> TripImpact:
    """origin 과 같은 trip_id 의 예약 전체를 각각 재계산한다. 분류 전(trip_id 없음)이면 origin 만."""
    related = [r for r in trip_reservations if origin.trip_id and r.trip_id == origin.trip_id]
    if not any(r.id == origin.id for r in related):
        related = [origin] + related
    items = []
    for r in sorted(related, key=lambda x: x.id):
        rep = calc_deadlines(r, attendances, conditions, now=now, buffer_minutes=buffer_minutes)
        items.append(ReservationImpact(reservation_id=r.id, name=r.name, outcome=_outcome(rep), report=rep))
    return TripImpact(
        conditions_met=conditions_met(attendances, conditions),
        headcount_yes=sum(a.status == AttendanceStatus.YES for a in attendances),
        headcount_pending=sum(a.status == AttendanceStatus.PENDING for a in attendances),
        items=items)
