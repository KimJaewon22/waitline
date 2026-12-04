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

    reducing = opt.kind == OptionKind.REDUCE_HEADCOUNT
    if reducing and (not r.policy.reduce_person_registered or not r.policy.reduce_person
                     or not r.policy.reduce_person.tiers):
        return None, ["인원 감소 규정 미확인"]
    n = opt.headcount
    if n is None or n < 1:
        return None, ["진행 인원(headcount)"]
    if r.amount_krw is None or r.party_size is None:
        return None, [m for m, v in (("예약 금액", r.amount_krw), ("예약 인원", r.party_size)) if v is None]
    if reducing:
        removed = r.party_size - n
        if removed <= 0:
            return None, ["등록 인원보다 적은 감소 후 인원(headcount)"]
        at = clock.to_kst(opt.at or now)
        tier = active_tier(r.policy.reduce_person.tiers, at)
        if tier is None:
            return None, ["해당 시점의 인원 감소 규정 미확인"]
        # 비율 수수료는 1인분을 원 단위로 절사한 뒤 감소 인원을 곱한다.
        unit_fee = tier.fee_krw
        if unit_fee is None:
            unit_fee = tier.fee_for(r.amount_krw) // r.party_size
        fee = removed * unit_fee
        refund_before_fee = r.amount_krw * removed // r.party_size
        total = r.amount_krw - refund_before_fee + fee
        note = f"{removed}명 감소, 1인당 수수료 {unit_fee:,}원, 차감 전 환불액 {refund_before_fee:,}원"
        return OptionResult(option=opt, fee_krw=fee, total_krw=total,
                            per_person_krw=total // n, note=note), []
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
