"""선택지별 비용 비교 (compare_options). 관련: T14.

읽기 전용: 예약·결제·참석 상태를 바꾸지 않는다. 계산에 필요한 값이 없으면 만들지 않고
그 선택지를 결과에서 빼고 확인할 항목을 돌려준다.
"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Tuple

from contracts import clock
from contracts.models import Reservation
from contracts.tool_specs import OptionKind, OptionResult, OptionSpec

from .deadlines import active_tier, cancel_fee_at


def evaluate_option(r: Reservation, opt: OptionSpec, now: Optional[datetime] = None
                    ) -> Tuple[Optional[OptionResult], List[str]]:
    """(결과, 부족한 정보). 부족하면 결과는 None."""
    now = now or clock.now()
    if opt.kind in (OptionKind.CANCEL_NOW, OptionKind.CANCEL_AT):
        at = now if opt.kind == OptionKind.CANCEL_NOW else opt.at
        if at is None:
            return None, ["취소 시각(at)"]
        at = clock.to_kst(at)
        fee = cancel_fee_at(r, at)
        if fee is None:
            tier = active_tier(r.policy.cancel, at) if r.policy.registered else None
            if tier is not None and tier.fee_percent is not None:  # 비율 구간인데 금액을 모름
                return None, ["예약 금액 (비율 수수료 계산)"]
            return None, [f"{at.strftime('%m/%d %H:%M')} 시점의 취소 수수료 규정"]
        return OptionResult(option=opt, fee_krw=fee, note=f"{at.strftime('%m/%d %H:%M')} 취소 수수료 {fee:,}원"), []

    # KEEP_WITH_HEADCOUNT
    n = opt.headcount
    if n is None or n < 1:
        return None, ["진행 인원(headcount)"]
    if r.amount_krw is None or r.party_size is None:
        return None, [m for m, v in (("예약 금액", r.amount_krw), ("예약 인원", r.party_size)) if v is None]
    if n == r.party_size:
        total, note = r.amount_krw, f"등록 인원 {n}명 그대로 진행"
    elif n > r.party_size:
        rule = r.policy.add_person
        if rule is None:
            if not r.policy.add_person_registered:
                return None, ["인원 추가 규정 (확인서에서 읽지 못함, 불가가 아니라 미확인)"]
            return None, ["인원 추가 규정"]
        if rule.requires_availability:
            return None, ["잔여 수량"]
        if now >= rule.guaranteed_until:
            return None, [f"인원 추가 가능 여부(보장 기한 {rule.guaranteed_until.strftime('%m/%d %H:%M')} 경과)"]
        extra = n - r.party_size
        if rule.max_extra_persons is None:
            return None, ["추가 가능한 인원 한도"]
        if extra > rule.max_extra_persons:
            return None, [f"{rule.max_extra_persons}명을 넘는 추가 인원({extra}명) 가능 여부"]
        total = r.amount_krw + extra * rule.extra_fee_krw
        note = f"{extra}명 추가 × {rule.extra_fee_krw:,}원 (예상, {rule.guaranteed_until.strftime('%m/%d %H:%M')}까지 보장)"
    else:
        return None, ["인원 감소 시 환불·수수료 규정"]
    return OptionResult(option=opt, fee_krw=0, total_krw=total, per_person_krw=total // n, note=note), []
