"""최적 결정 시점 추천 (recommend_decision_time). 읽기 전용.

질문: "취소 수수료 구간과 미정 참석자의 답변 지연을 고려할 때, 언제 결정하는 게 기대 비용이 가장 적은가?"

모델 (단순·설명 가능, 모든 가정은 입력 파라미터이고 결과에 그대로 싣는다)
- 미정 참석자 i 는 답변 예정 시각 E_i 에 (1 - late_prob) 확률로 답하고,
  late_prob 확률로 E_i + late_delay_minutes 에 답한다 (그 뒤에는 반드시 답한다).
- 답한 사람은 decline_prob 확률로 불참, 아니면 참석. 서로 독립.
- 결정 시각 t 에 '확정 참석(이미 YES + t 까지 답하고 참석한 미정자)'이 최소 진행 인원 이상이면 예약을 유지(비용 0),
  아니면 t 에 취소한다: 비용 = t 시점 취소 수수료.
- 취소했는데 끝까지 기다렸다면 인원이 충족됐을 확률(=불필요한 취소)에는 손실 unnecessary_cancel_loss_krw 를 더한다 (기본 0).
기대 비용(t) = (1 - P(t 에 충족 확정)) * fee(t) + loss * (P(최종 충족) - P(t 에 충족 확정))
후보 시각: 지금, 각 수수료 구간의 권장 처리 시각(마감 - 여유), 각 답변 도착 시각(E_i, E_i+지연).
마지막 구간의 권장 처리 시각 이후는 후보에서 제외한다.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import List, Optional

from pydantic import BaseModel

from contracts import clock
from contracts.models import Attendance, AttendanceStatus, Condition, Reservation

from .deadlines import active_tier, effective_min_headcount, required_person_ids

DEFAULT_LATE_PROB = 0.3  # 예정 시각을 넘겨 늦게 답할 확률
DEFAULT_DECLINE_PROB = 0.3  # 답한 사람이 불참일 확률
DEFAULT_LATE_DELAY_MINUTES = 1440  # 늦은 답변은 예정 시각보다 24시간 뒤
DEFAULT_UNNECESSARY_CANCEL_LOSS_KRW = 0  # 불필요한 취소의 추가 손실 (모르면 0, 입력으로 조정)


class TimingCandidate(BaseModel):
    at: datetime
    fee_krw: int
    p_confirmed: float  # 이 시각에 인원 충족이 확정될 확률 (확정되면 유지, 비용 0)
    expected_cost_krw: float
    label: str


class TimingResult(BaseModel):
    best: Optional[TimingCandidate] = None
    candidates: List[TimingCandidate] = []
    p_final_sufficient: Optional[float] = None
    assumptions: dict = {}
    missing_info: List[str] = []
    reasoning: List[str] = []


def _fmt(dt: datetime) -> str:
    return dt.strftime("%m/%d %H:%M")


def _p_at_least(base_yes: int, probs: List[float], need: int) -> float:
    """base_yes + (독립 베르누이 합) >= need 일 확률 (포아송 이항 DP)."""
    dist = [1.0]
    for p in probs:
        nxt = [0.0] * (len(dist) + 1)
        for k, v in enumerate(dist):
            nxt[k] += v * (1 - p)
            nxt[k + 1] += v * p
        dist = nxt
    return sum(v for k, v in enumerate(dist) if base_yes + k >= need)


def _p_replied_yes(att: Attendance, t: datetime, late_prob: float, decline_prob: float,
                   late_delay: timedelta, now: datetime) -> float:
    """t 까지 답하고 참석일 확률, '지금까지 답이 없다'는 조건부.
    예정 시각이 이미 지났는데 PENDING 이면 정시 답변 가능성은 사라졌다(늦은 답변만 남는다).
    늦은 답변 시각까지 지났으면 도착 시각을 알 수 없으므로 보수적으로 확정 불가(0)로 둔다."""
    e = att.expected_reply_at
    if e <= now:
        late_at = e + late_delay
        return (1 - decline_prob) if (late_at > now and t >= late_at) else 0.0
    replied = 0.0
    if t >= e:
        replied += 1 - late_prob
    if t >= e + late_delay:
        replied += late_prob
    return replied * (1 - decline_prob)


def _p_sufficient(yes: int, other_probs: List[float], req_probs: List[float], need: int) -> float:
    """필수 참석자(req) 전원이 참석이고 전체 참석 수가 need 이상일 확률.
    req_probs 에 0 이 있으면(불참 확정) 0. 필수 참석자는 인원수에도 포함된다."""
    p_req = 1.0
    for p in req_probs:
        p_req *= p
    return p_req * _p_at_least(yes + len(req_probs), other_probs, need)


def recommend_decision_time(
        r: Reservation, attendances: List[Attendance], conditions: List[Condition], *,
        now: Optional[datetime] = None, buffer_minutes: int = 30,
        late_prob: float = DEFAULT_LATE_PROB, decline_prob: float = DEFAULT_DECLINE_PROB,
        late_delay_minutes: int = DEFAULT_LATE_DELAY_MINUTES,
        unnecessary_cancel_loss_krw: int = DEFAULT_UNNECESSARY_CANCEL_LOSS_KRW) -> TimingResult:
    """기대 비용이 가장 낮은 결정 시각. 근거가 부족하면 값을 만들지 않고 missing_info 를 돌려준다."""
    now = clock.to_kst(now) if now is not None else clock.now()
    assumptions = {"late_prob": late_prob, "decline_prob": decline_prob,
                   "late_delay_minutes": late_delay_minutes, "buffer_minutes": buffer_minutes,
                   "unnecessary_cancel_loss_krw": unnecessary_cancel_loss_krw}
    out = TimingResult(assumptions=assumptions)
    if not r.policy.registered or not r.policy.cancel:
        out.missing_info.append("취소·변경 규정(기한과 수수료)")
    need = effective_min_headcount(r, conditions)
    if need is None:
        out.missing_info.append("최소 진행 인원")
    pending = [a for a in attendances if a.status == AttendanceStatus.PENDING]
    if any(a.expected_reply_at is None for a in pending):
        out.missing_info.append("미정 참석자 전원의 답변 예정 시각")
    by_user = {a.user_id: a for a in attendances}
    required = required_person_ids(conditions)
    for uid in required:
        if uid not in by_user:
            out.missing_info.append(f"필수 참석자 {uid}의 참석 응답")
    if any(t.fee_for(r.amount_krw) is None for t in r.policy.cancel):  # 금액 미상 구간은 비용을 만들지 않는다
        out.missing_info.append("예약 금액 (비율 수수료 계산)" if r.amount_krw is None else "취소 수수료 금액")
    if out.missing_info:
        out.reasoning.append("근거가 부족해 추천 시각을 계산하지 않는다.")
        return out

    tiers = sorted(r.policy.cancel, key=lambda t: t.deadline)
    last_allowed = tiers[-1].deadline - timedelta(minutes=buffer_minutes)
    delay = timedelta(minutes=late_delay_minutes)
    yes = sum(1 for a in attendances if a.status == AttendanceStatus.YES)
    # 필수 참석자: 불참(NO)이면 충족 불가, 미정이면 반드시 참석해야 충족. 확정 참석(YES)은 이미 yes 에 포함
    req_blocked = any(by_user[u].status == AttendanceStatus.NO for u in required)
    req_pending = [by_user[u] for u in required if by_user[u].status == AttendanceStatus.PENDING]
    other_pending = [a for a in pending if a.user_id not in {x.user_id for x in req_pending}]

    def p_ok_at(at: datetime) -> float:
        if req_blocked:
            return 0.0
        return _p_sufficient(
            yes, [_p_replied_yes(a, at, late_prob, decline_prob, delay, now) for a in other_pending],
            [_p_replied_yes(a, at, late_prob, decline_prob, delay, now) for a in req_pending], need)

    points = {now: "지금"}
    for t in tiers:
        points.setdefault(t.deadline - timedelta(minutes=buffer_minutes), f"{_fmt(t.deadline)} 마감 권장 처리 시각")
    for a in pending:
        points.setdefault(a.expected_reply_at, f"{a.user_id} 답변 예정")
        points.setdefault(a.expected_reply_at + delay, f"{a.user_id} 늦은 답변")
    p_final = 0.0 if req_blocked else _p_sufficient(
        yes, [1 - decline_prob] * len(other_pending), [1 - decline_prob] * len(req_pending), need)

    cands: List[TimingCandidate] = []
    for at in sorted(points):
        if at < now or at > last_allowed:
            continue
        tier = active_tier(tiers, at)
        if tier is None:
            continue
        p_ok = p_ok_at(at)
        fee = tier.fee_for(r.amount_krw)
        cost = (1 - p_ok) * fee + unnecessary_cancel_loss_krw * max(p_final - p_ok, 0.0)
        cands.append(TimingCandidate(at=at, fee_krw=fee, p_confirmed=round(p_ok, 4),
                                     expected_cost_krw=round(cost, 2), label=points[at]))
    if not cands:
        out.missing_info.append("결정 가능한 시각(모든 취소 구간의 권장 처리 시각이 지났다)")
        out.reasoning.append("남은 취소 구간이 없어 추천할 시각이 없다.")
        return out
    best = min(cands, key=lambda c: (c.expected_cost_krw, c.at))  # 동률이면 더 이른 시각
    out.candidates, out.best, out.p_final_sufficient = cands, best, round(p_final, 4)
    out.reasoning = [
        f"최소 진행 인원 {need}명, 확정 참석 {yes}명, 미정 {len(pending)}명 (불참 확률 {decline_prob:.0%}, "
        f"늦은 답변 확률 {late_prob:.0%}, 지연 {late_delay_minutes}분 가정).",
        f"추천 시각 {_fmt(best.at)} ({best.label}): 취소 수수료 {best.fee_krw:,}원, "
        f"인원 충족 확정 확률 {best.p_confirmed:.0%}, 기대 비용 {best.expected_cost_krw:,.0f}원.",
        f"지금({_fmt(cands[0].at)}) 결정하면 기대 비용 {cands[0].expected_cost_krw:,.0f}원.",
    ]
    overdue = [a.user_id for a in pending if a.expected_reply_at <= now]
    if overdue:
        out.reasoning.append(
            f"{', '.join(overdue)}은(는) 답변 예정 시각이 지났는데도 미응답이므로 정시 답변 가능성을 빼고 "
            f"늦은 답변({late_delay_minutes}분 지연)만 남은 것으로 본다. 그 시각도 지났으면 도착 시각을 알 수 없어 확정 불가로 본다.")
    if required:
        out.reasoning.append("필수 참석자 조건 반영: " + ("불참 확정이 있어 충족 불가." if req_blocked else
                             "필수 참석자 전원 참석 + 최소 인원 모두 충족해야 유지."))
    return out
