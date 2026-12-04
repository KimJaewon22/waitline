"""결정 항목별 실제 마감·권장 처리 시각 계산 (calc_deadlines). 관련: T12, T13, T15, T16.

원칙
- 현재 시각은 contracts.clock 만 쓴다.
- 실제 마감(deadline_at)과 권장 처리 시각(last_wait_at = 마감 - 여유)은 항상 분리한다.
- 결정 항목(취소·인원 추가·유지)마다 자기 기한으로 계산한다. 가장 빠른 기한 하나를 모두에 쓰지 않는다.
- 근거가 부족하면 값을 만들지 않고 MISSING_INFO 와 확인할 항목을 돌려준다.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel

from contracts import clock
from contracts.models import (Attendance, AttendanceStatus, Condition,
                              ConditionKind, FeeTier, Reservation)


class DecisionKind(str, Enum):
    CANCEL = "cancel"  # 취소·수수료 구간 (무료 취소 포함)
    ADD_PERSON = "add_person"  # 인원 추가
    REDUCE_PERSON = "reduce_person"
    KEEP = "keep"  # 예약 유지 (참석·조건에 의존하는지)


class DecisionStatus(str, Enum):
    OPEN = "open"  # 마감 전, 권장 시각 전
    RECOMMENDED_REACHED = "recommended_reached"  # 권장 처리 시각 도달 (마감은 아직)
    PASSED = "passed"  # 실제 마감 지남
    KEEPABLE = "keepable"  # 유지 가능 (미정 답변과 무관)
    WAIT_OK = "wait_ok"  # 답변을 기다려도 됨 (답변 예정 시각 ≤ 권장 시각)
    REPLY_TIME_ADJUST = "reply_time_adjust"  # 답변 시각 조정 필요
    CONDITION_UNMET = "condition_unmet"  # 확정된 응답만으로 조건을 채울 수 없음
    MISSING_INFO = "missing_info"


class Decision(BaseModel):
    kind: DecisionKind
    label: str
    status: DecisionStatus
    deadline_at: Optional[datetime] = None  # 실제 마감
    last_wait_at: Optional[datetime] = None  # 권장 처리 시각
    buffer_minutes: int
    recommended_reached: bool = False
    applied_tier: Optional[FeeTier] = None
    current_fee_krw: Optional[int] = None  # 지금 처리했을 때 수수료 (CANCEL)
    depends_on: List[str] = []  # 답을 기다리는 사용자 id
    reply_expected_at: Optional[datetime] = None
    missing_info: List[str] = []
    reasoning: List[str] = []


class DeadlineReport(BaseModel):
    reservation_id: str
    now: datetime
    buffer_minutes: int
    decisions: List[Decision]

    def get(self, kind: DecisionKind) -> Optional[Decision]:
        return next((d for d in self.decisions if d.kind == kind), None)


def _fmt(dt: datetime) -> str:
    return dt.strftime("%m/%d %H:%M")


def active_tier(tiers: List[FeeTier], at: datetime) -> Optional[FeeTier]:
    """at 시점에 적용되는 구간: deadline 이 at 보다 뒤인 구간 중 가장 빠른 것.
    '까지' 는 마감 시각 정각에 끝난 것으로 본다 (18:00 정각은 다음 구간)."""
    for t in sorted(tiers, key=lambda t: t.deadline):
        if at < t.deadline:
            return t
    return None


def _cancel_decision(r: Reservation, now: datetime, buffer: int) -> Decision:
    if not r.policy.registered or not r.policy.cancel:
        return Decision(
            kind=DecisionKind.CANCEL, label="취소", status=DecisionStatus.MISSING_INFO,
            buffer_minutes=buffer, missing_info=["취소·변경 규정(기한과 수수료)"],
            reasoning=["취소 조건이 등록되어 있지 않아 기한을 계산하지 않는다."])
    tier = active_tier(r.policy.cancel, now)
    if tier is None:
        last = max(r.policy.cancel, key=lambda t: t.deadline)
        return Decision(
            kind=DecisionKind.CANCEL, label="취소", status=DecisionStatus.PASSED,
            deadline_at=last.deadline, last_wait_at=last.deadline - timedelta(minutes=buffer),
            buffer_minutes=buffer, recommended_reached=True,
            missing_info=["마지막 구간 이후의 취소 수수료"],
            reasoning=[f"등록된 마지막 취소 구간({_fmt(last.deadline)})이 지났고 이후 수수료는 자료에 없다."])
    last_wait = tier.deadline - timedelta(minutes=buffer)
    reached = now >= last_wait
    fee = tier.fee_for(r.amount_krw)
    missing = [] if fee is not None else ["예약 금액 (비율 수수료 계산)"]
    fee_text = (f"{tier.fee_percent:g}%" + (f"({fee:,}원)" if fee is not None else "(금액 미상)")
                if tier.fee_percent is not None else f"{fee:,}원")
    reasoning = [f"현재 적용 구간: {_fmt(tier.deadline)}까지 수수료 {fee_text}."
                 f" 실제 마감 {_fmt(tier.deadline)}, 권장 처리 {_fmt(last_wait)} (여유 {buffer}분)."]
    if reached:
        reasoning.append("권장 처리 시각에 도달했다.")
    return Decision(
        kind=DecisionKind.CANCEL, label="취소", status=(
            DecisionStatus.RECOMMENDED_REACHED if reached else DecisionStatus.OPEN),
        deadline_at=tier.deadline, last_wait_at=last_wait, buffer_minutes=buffer,
        recommended_reached=reached, applied_tier=tier, current_fee_krw=fee,
        missing_info=missing, reasoning=reasoning)


def _add_person_decision(r: Reservation, now: datetime, buffer: int,
                         pending: List[Attendance]) -> Optional[Decision]:
    rule = r.policy.add_person
    if rule is None:
        if not r.policy.add_person_registered:
            # 규정을 읽지 못함 → '인원 추가 불가'가 아니라 '규정 미확인'
            return Decision(
                kind=DecisionKind.ADD_PERSON, label="인원 추가", status=DecisionStatus.MISSING_INFO,
                buffer_minutes=buffer, missing_info=["인원 추가 규정"],
                reasoning=["인원 추가 규정을 확인하지 못했다. 불가능하다는 뜻이 아니므로"
                           " 업체나 확인서에서 규정을 확인해야 한다."])
        return None
    if rule.requires_availability:
        # 잔여 수량이 있을 때만 가능 → 추가 보장도, 확정 마감도 만들지 않는다 (T16)
        return Decision(
            kind=DecisionKind.ADD_PERSON, label="인원 추가", status=DecisionStatus.MISSING_INFO,
            buffer_minutes=buffer, missing_info=["잔여 수량"],
            reasoning=["인원 추가는 잔여 수량이 있을 때만 가능하므로 보장·확정 마감을 제시하지 않는다."
                       " 업체에 잔여 수량을 확인해야 한다."])
    deadline = rule.guaranteed_until
    last_wait = deadline - timedelta(minutes=buffer)
    passed = now >= deadline
    reached = now >= last_wait
    status = (DecisionStatus.PASSED if passed else
              DecisionStatus.RECOMMENDED_REACHED if reached else DecisionStatus.OPEN)
    reasoning = [f"인원 추가 보장 {_fmt(deadline)}까지(1인 {rule.extra_fee_krw:,}원)."
                 f" 권장 처리 {_fmt(last_wait)} (여유 {buffer}분)."]
    replies = [a.expected_reply_at for a in pending if a.expected_reply_at]
    reply_at = max(replies) if len(replies) == len(pending) and replies else None
    depends = [a.user_id for a in pending]
    if depends and not passed:
        if reply_at is None:
            return Decision(
                kind=DecisionKind.ADD_PERSON, label="인원 추가", status=DecisionStatus.MISSING_INFO,
                deadline_at=deadline, last_wait_at=last_wait, buffer_minutes=buffer,
                recommended_reached=reached, depends_on=depends,
                missing_info=["미정 참석자 전원의 답변 예정 시각"], reasoning=reasoning)
        if reached or reply_at > last_wait:
            status = DecisionStatus.REPLY_TIME_ADJUST
            reasoning.append(f"미정 참석자 답변 예정 {_fmt(reply_at)}, 권장 시각 "
                             + ("에 이미 도달해 더 기다리지 않는다." if reached
                                else "을 넘어 답변 시각 조정이 필요하다."))
        else:
            status = DecisionStatus.WAIT_OK
            reasoning.append(f"미정 참석자 답변 예정 {_fmt(reply_at)} → 권장 시각 이전이라 기다려도 된다.")
    return Decision(
        kind=DecisionKind.ADD_PERSON, label="인원 추가", status=status,
        deadline_at=deadline, last_wait_at=last_wait, buffer_minutes=buffer,
        recommended_reached=reached, depends_on=depends, reply_expected_at=reply_at,
        reasoning=reasoning)


def _reduce_person_decision(r: Reservation, now: datetime, buffer: int) -> Optional[Decision]:
    rule = r.policy.reduce_person
    base = dict(kind=DecisionKind.REDUCE_PERSON, label="인원 감소", buffer_minutes=buffer)
    if not r.policy.reduce_person_registered or (rule is not None and not rule.tiers):
        return Decision(**base, status=DecisionStatus.MISSING_INFO, missing_info=["인원 감소 규정 미확인"])
    if rule is None:
        return None
    tier = active_tier(rule.tiers, now)
    deadline = tier.deadline if tier else max(t.deadline for t in rule.tiers)
    last_wait = deadline - timedelta(minutes=buffer)
    reached = now >= last_wait
    status = (DecisionStatus.PASSED if tier is None else
              DecisionStatus.RECOMMENDED_REACHED if reached else DecisionStatus.OPEN)
    return Decision(**base, status=status, deadline_at=deadline, last_wait_at=last_wait,
                    recommended_reached=reached,
                    missing_info=[] if tier else ["마지막 구간 이후의 인원 감소 규정 미확인"],
                    reasoning=[f"인원 감소 마감 {_fmt(deadline)}, 권장 처리 {_fmt(last_wait)}."])


def effective_min_headcount(r: Reservation, conditions: List[Condition]) -> Optional[int]:
    """예약(업체) 최소 인원과 여행 진행 조건의 최소 인원 중 더 엄격한 값."""
    mins = [int(c.params["min_headcount"]) for c in conditions
            if c.kind == ConditionKind.MIN_HEADCOUNT and "min_headcount" in c.params]
    if r.min_participants is not None:
        mins.append(r.min_participants)
    return max(mins) if mins else None


def required_person_ids(conditions: List[Condition]) -> List[str]:
    """필수 참석자 조건의 사용자 id (params["user_id"] 가정, 문서에 키 이름 규정 없음)."""
    return [str(c.params["user_id"]) for c in conditions
            if c.kind == ConditionKind.REQUIRED_PERSON and c.params.get("user_id")]


def _keep_decision(r: Reservation, now: datetime, buffer: int, cancel: Decision,
                   attendances: List[Attendance],
                   conditions: List[Condition]) -> Optional[Decision]:
    """'예약을 유지해도 되는가'가 미정 참석자의 답에 의존하는지. 기한은 취소 구간(cancel)을 따른다."""
    status_of = {a.user_id: a for a in attendances}
    yes = [a for a in attendances if a.status == AttendanceStatus.YES]
    pending = [a for a in attendances if a.status == AttendanceStatus.PENDING]
    min_n = effective_min_headcount(r, conditions)
    required = required_person_ids(conditions)
    if min_n is None and not required:
        return None
    base = dict(kind=DecisionKind.KEEP, label="예약 유지", buffer_minutes=buffer,
                deadline_at=cancel.deadline_at, last_wait_at=cancel.last_wait_at,
                recommended_reached=cancel.recommended_reached, applied_tier=cancel.applied_tier)
    reasoning: List[str] = []
    unmet: List[str] = []
    depends: List[str] = []
    for uid in required:
        att = status_of.get(uid)
        if att is None or att.status == AttendanceStatus.PENDING:
            depends.append(uid)
            reasoning.append(f"필수 참석자 {uid}의 답이 아직 없다.")
        elif att.status == AttendanceStatus.NO:
            unmet.append(f"필수 참석자 {uid} 불참")
    if min_n is not None:
        if len(yes) >= min_n:
            reasoning.append(f"확정 참석 {len(yes)}명으로 최소 {min_n}명 충족.")
        elif len(yes) + len(pending) < min_n:
            unmet.append(f"확정 {len(yes)}명 + 미정 {len(pending)}명으로 최소 {min_n}명 미달")
        else:
            depends.extend(a.user_id for a in pending)
            reasoning.append(f"확정 {len(yes)}명, 최소 {min_n}명 → 미정 {len(pending)}명의 답에 달려 있다.")
    if unmet:
        return Decision(status=DecisionStatus.CONDITION_UNMET, reasoning=reasoning + unmet, **base)
    depends = list(dict.fromkeys(depends))
    if not depends:
        return Decision(status=DecisionStatus.KEEPABLE, reasoning=reasoning + [
            "미정 답변과 무관하게 유지 가능하다."], **base)
    if cancel.deadline_at is None:
        return Decision(status=DecisionStatus.MISSING_INFO, depends_on=depends,
                        missing_info=list(cancel.missing_info),
                        reasoning=reasoning + ["취소 기한 정보가 없어 기다려도 되는지 알 수 없다."], **base)
    replies = [status_of[u].expected_reply_at for u in depends
               if u in status_of and status_of[u].expected_reply_at]
    if len(replies) < len(depends):
        return Decision(status=DecisionStatus.MISSING_INFO, depends_on=depends,
                        missing_info=["답을 기다리는 참석자의 답변 예정 시각"], reasoning=reasoning, **base)
    reply_at = max(replies)
    ok = (not cancel.recommended_reached) and reply_at <= cancel.last_wait_at  # type: ignore[operator]
    reasoning.append(f"답변 예정 {_fmt(reply_at)}, 이 결정의 권장 처리 {_fmt(cancel.last_wait_at)}"  # type: ignore[arg-type]
                     f" (실제 마감 {_fmt(cancel.deadline_at)}).")
    reasoning.append("답변을 기다려도 된다." if ok else
                     "권장 처리 시각에 이미 도달해 더 기다리지 않는다." if cancel.recommended_reached else
                     f"{_fmt(cancel.last_wait_at)} 전 결정이 필요하다. 답변 시각 조정이 필요하다.")  # type: ignore[arg-type]
    return Decision(status=DecisionStatus.WAIT_OK if ok else DecisionStatus.REPLY_TIME_ADJUST,
                    depends_on=depends, reply_expected_at=reply_at, reasoning=reasoning, **base)


def calc_deadlines(reservation: Reservation, attendances: List[Attendance],
                   conditions: List[Condition], *, now: Optional[datetime] = None,
                   buffer_minutes: int = 30) -> DeadlineReport:
    """예약 1건의 결정 항목별 기한. attendances·conditions 는 같은 여행의 것."""
    now = clock.to_kst(now) if now is not None else clock.now()
    pending = [a for a in attendances if a.status == AttendanceStatus.PENDING]
    decisions: List[Decision] = []
    cancel = _cancel_decision(reservation, now, buffer_minutes)
    decisions.append(cancel)
    add = _add_person_decision(reservation, now, buffer_minutes, pending)
    if add is not None:
        decisions.append(add)
    reduce = _reduce_person_decision(reservation, now, buffer_minutes)
    if reduce is not None:
        decisions.append(reduce)
    keep = _keep_decision(reservation, now, buffer_minutes, cancel, attendances, conditions)
    if keep is not None:
        decisions.append(keep)
    return DeadlineReport(reservation_id=reservation.id, now=now,
                          buffer_minutes=buffer_minutes, decisions=decisions)


# ---------- 상대 날짜 표현 (T16: 기준일 없는 '내일까지') ----------
class RelativeDeadline(BaseModel):
    resolved_date: Optional[date] = None
    missing_info: List[str] = []


_REL_DAYS = {"오늘까지": 0, "내일까지": 1, "모레까지": 2}


def resolve_relative_deadline(expr: str, reference_date: Optional[date]) -> RelativeDeadline:
    """'내일까지' 같은 표현을 날짜로 바꾼다. 기준일이 없으면 만들지 않고 확인할 항목을 돌려준다.
    시각은 표현에 없으므로 날짜만 돌려준다(시각을 정하지 않는다)."""
    key = expr.strip()
    if key not in _REL_DAYS:
        return RelativeDeadline(missing_info=[f"지원하지 않는 기한 표현: {expr}"])
    if reference_date is None:
        return RelativeDeadline(missing_info=["기준일"])
    return RelativeDeadline(resolved_date=reference_date + timedelta(days=_REL_DAYS[key]))


def fee_at(r: Reservation, at: datetime, operation: str = "cancel") -> Optional[int]:
    """at 시점에 취소(또는 변경)하면 드는 수수료. 규정이 없거나 등록된 구간이 모두 지났거나
    비율 수수료인데 예약 금액을 모르면 None(값을 만들지 않는다)."""
    if not r.policy.registered:
        return None
    tiers = r.policy.change if operation == "change" else r.policy.cancel
    tier = active_tier(tiers, at)
    return tier.fee_for(r.amount_krw) if tier else None


def cancel_fee_at(r: Reservation, at: datetime) -> Optional[int]:
    return fee_at(r, at, "cancel")
