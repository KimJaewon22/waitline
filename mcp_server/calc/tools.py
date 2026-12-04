"""calc 도구 묶음 (담당: 팀장). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""
from __future__ import annotations

from typing import List

from contracts import clock
from contracts.execution_log import BasisStep, ExecutionRecord
from contracts.tool_specs import (
    CompareOptionsIn,
    CompareOptionsOut,
    CostIn,
    CostOut,
    DecisionTimeCandidate,
    DecisionTimeIn,
    DecisionTimeOut,
    ErrorCode,
    ImpactDecision,
    ImpactOut,
    DecisionDeadline,
    LastWaitIn,
    LastWaitOut,
    OptionResult,
    ReservationIdIn,
    TravelFeasibilityIn,
    TravelFeasibilityOut,
)

from .data import get_data_source
from .impact import impact_related
from .timing import recommend_decision_time as _recommend
from .travel import check_travel
from .options import evaluate_option
from .deadlines import DeadlineReport, DecisionKind, calc_deadlines, fee_at


def _in_scope(ds, r, actor_id: str, room_id=None) -> bool:
    """접근 권한 + (단체 채팅이면) 요청한 방의 예약만. 개인 채팅(room_id 없음)은 접근 가능한 전체."""
    if not ds.can_access(actor_id, r):
        return False
    return room_id is None or (r.location.room_id == room_id)


def _load(actor_id: str, reservation_id: str, room_id=None):
    """권한·존재 검사. 없는 예약과 접근 불가 예약을 구분하지 않는다(존재 여부 비노출, T26)."""
    ds = get_data_source()
    r = ds.get_reservation(reservation_id)
    if r is None or not _in_scope(ds, r, actor_id, room_id):
        return None, ErrorCode.PERMISSION_DENIED
    return r, None


def _fail(out_cls, tool: str, args, code: ErrorCode):
    msg = "접근할 수 없는 예약입니다."
    return out_cls(ok=False, error=msg, error_code=code, record=ExecutionRecord(
        tool=tool, input_summary=f"reservation_id={args.reservation_id}", ok=False,
        error=msg, actor_id=args.actor_id))


def _buffer_for(ds, trip_id):
    """여행별 여유 시간 > 전역 기본값. buffer_for 가 없는 단순 데이터 소스도 허용."""
    fn = getattr(ds, "buffer_for", None)
    return fn(trip_id) if fn else ds.buffer_minutes


def _fmt(dt) -> str:
    return dt.strftime("%m/%d %H:%M") if dt else "미정"


def _won(v) -> str:
    return "미상" if v is None else f"{v:,}원"


def _decision_basis(d, now, amount_krw=None) -> BasisStep:
    """결정 항목 하나의 근거: 입력(마감·여유·현재 시각) -> 규칙 -> 결과(권장 처리 시각·판정)."""
    inputs = [f"현재 시각 {_fmt(now)}", f"실제 마감 {_fmt(d.deadline_at)}", f"처리 여유 {d.buffer_minutes}분"]
    if d.applied_tier is not None:
        inputs.append(f"적용 구간 수수료 {_won(d.applied_tier.fee_for(amount_krw))}")
    if d.depends_on:
        inputs.append("답변 대기: " + ", ".join(d.depends_on))
    if d.missing_info:
        inputs.append("확인 필요: " + ", ".join(d.missing_info))
    return BasisStep(
        title=d.label, inputs=inputs,
        rule="권장 처리 시각 = 실제 마감 - 처리 여유. " + " ".join(d.reasoning),
        result=f"권장 {_fmt(d.last_wait_at)} / 마감 {_fmt(d.deadline_at)} / 판정 {d.status.value}")


def report_for(reservation, ds=None, now=None) -> DeadlineReport:
    ds = ds or get_data_source()
    return calc_deadlines(
        reservation, ds.trip_attendances(reservation.trip_id) if reservation.trip_id else [],
        ds.trip_conditions(reservation.trip_id) if reservation.trip_id else [],
        now=now, buffer_minutes=_buffer_for(ds, reservation.trip_id))


def calc_last_wait(args: LastWaitIn) -> LastWaitOut:
    """결정 항목별 실제 마감·권장 처리 시각 계산  (관련: T12, T13, T15, T16, T17)

    결정 항목별 기한은 decisions 에 싣고, last_wait_at·deadline_at 은 취소 결정의 값을 대표값으로 돌려준다.
    """
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(LastWaitOut, "calc_last_wait", args, code)
    ds = get_data_source()
    report = report_for(r, ds)
    cancel = report.get(DecisionKind.CANCEL)
    reasoning: List[str] = []
    for d in report.decisions:
        reasoning.append(f"[{d.label}/{d.status.value}] " + " ".join(d.reasoning))
    after = {"decisions": [d.model_dump(mode="json") for d in report.decisions]}
    rec = ExecutionRecord(tool="calc_last_wait", input_summary=f"reservation_id={r.id}",
                          ok=True, after=after, sources=[r.source], actor_id=args.actor_id,
                          basis=[_decision_basis(d, report.now, r.amount_krw) for d in report.decisions])
    missing = [m for d in report.decisions for m in d.missing_info]
    return LastWaitOut(
        ok=True, decisions=[DecisionDeadline(
            kind=d.kind.value, label=d.label, status=d.status.value, deadline_at=d.deadline_at,
            last_wait_at=d.last_wait_at, depends_on=d.depends_on, missing_info=d.missing_info,
            reasoning=d.reasoning) for d in report.decisions],
        last_wait_at=cancel.last_wait_at, deadline_at=cancel.deadline_at,
        applied_tier=cancel.applied_tier, buffer_minutes=report.buffer_minutes,
        reasoning=reasoning + ([f"확인 필요: {', '.join(missing)}"] if missing else []), record=rec)


def calc_cost(args: CostIn) -> CostOut:
    """특정 시점의 취소·변경 비용 계산  (관련: T14, T15)"""
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(CostOut, "calc_cost", args, code)
    at = clock.to_kst(args.at) if args.at else clock.now()
    op = args.operation.value
    label = "변경" if op == "change" else "취소"
    fee = fee_at(r, at, op)
    summary = f"reservation_id={r.id} at={at.isoformat()} operation={op}"
    if fee is None:
        msg = f"해당 시점의 {label} 수수료 규정이 없어 비용을 계산할 수 없다(확인 필요: {label} 규정)."
        return CostOut(ok=False, error=msg, error_code=ErrorCode.MISSING_INFO, record=ExecutionRecord(
            tool="calc_cost", input_summary=summary, ok=False, error=msg, actor_id=args.actor_id))
    # 금액·인원이 없으면 0 이 아니라 None (미상)
    refund = max(r.amount_krw - fee, 0) if r.amount_krw is not None else None
    per = r.amount_krw // r.party_size if (r.amount_krw is not None and r.party_size) else None
    unknown = [k for k, v in (("refund_krw", refund), ("per_person_krw", per)) if v is None]
    return CostOut(ok=True, fee_krw=fee, refund_krw=refund, per_person_krw=per,
                   record=ExecutionRecord(tool="calc_cost", input_summary=summary, ok=True,
                                          after={"fee_krw": fee, "unknown": unknown}, sources=[r.source],
                                          actor_id=args.actor_id, basis=[BasisStep(
                                              title=f"{label} 비용", inputs=[
                                                  f"기준 시각 {_fmt(at)}", f"결제 금액 {_won(r.amount_krw)}",
                                                  f"예약 인원 {r.party_size if r.party_size else '미상'}"],
                                              rule=f"기준 시각에 적용되는 {label} 규정 구간의 수수료. 환불 = 결제 금액 - 수수료",
                                              result=f"수수료 {_won(fee)} / 환불 {_won(refund)} / 1인 {_won(per)}")]))


def compare_options(args: CompareOptionsIn) -> CompareOptionsOut:
    """선택지별 비용 비교(읽기 전용)  (관련: T14)

    계산할 수 없는 선택지는 결과에서 빼고 ok=False(MISSING_INFO)와 확인할 항목을 돌려준다.
    """
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(CompareOptionsOut, "compare_options", args, code)
    now = clock.now()
    results: List[OptionResult] = []
    missing: List[str] = []
    for opt in args.options:
        res, miss = evaluate_option(r, opt, now)
        if res is not None:
            results.append(res)
        else:
            missing.append(f"{opt.kind.value}: {', '.join(miss)}")
    summary = f"reservation_id={r.id} options={len(args.options)}"
    rec = ExecutionRecord(tool="compare_options", input_summary=summary, ok=not missing,
                          error=("확인 필요: " + "; ".join(missing)) if missing else None,
                          after={"results": [x.model_dump(mode="json") for x in results],
                                 "read_only": True},
                          sources=[r.source], actor_id=args.actor_id,
                          basis=[BasisStep(
                              title=f"선택지 비교: {x.option.kind.value}",
                              inputs=[f"기준 시각 {_fmt(now)}", f"결제 금액 {_won(r.amount_krw)}"],
                              rule=x.note or "선택지별 수수료 규정 적용 (읽기 전용 비교)",
                              result=f"수수료 {_won(x.fee_krw)} / 합계 {_won(x.total_krw)} / 1인 {_won(x.per_person_krw)}")
                              for x in results])
    if missing:
        return CompareOptionsOut(ok=False, error=rec.error, error_code=ErrorCode.MISSING_INFO,
                                 results=results, record=rec)
    return CompareOptionsOut(ok=True, results=results, record=rec)


def recommend_decision_time(args: DecisionTimeIn) -> DecisionTimeOut:
    """취소 수수료 구간·답변 지연 확률 기반 최적 결정 시점 추천(읽기 전용)  (관련: T12, T15)"""
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(DecisionTimeOut, "recommend_decision_time", args, code)
    ds = get_data_source()
    res = _recommend(
        r, ds.trip_attendances(r.trip_id) if r.trip_id else [],
        ds.trip_conditions(r.trip_id) if r.trip_id else [], buffer_minutes=_buffer_for(ds, r.trip_id),
        late_prob=args.late_prob, decline_prob=args.decline_prob,
        late_delay_minutes=args.late_delay_minutes,
        unnecessary_cancel_loss_krw=args.unnecessary_cancel_loss_krw)
    ok = res.best is not None
    msg = None if ok else "확인 필요: " + ", ".join(res.missing_info)
    rec = ExecutionRecord(
        tool="recommend_decision_time", input_summary=f"reservation_id={r.id}", ok=ok, error=msg,
        after={"assumptions": res.assumptions, "read_only": True,
               "candidates": [c.model_dump(mode="json") for c in res.candidates]},
        sources=[r.source], actor_id=args.actor_id)
    return DecisionTimeOut(
        ok=ok, error=msg, error_code=None if ok else ErrorCode.MISSING_INFO,
        recommended_at=res.best.at if res.best else None,
        expected_cost_krw=res.best.expected_cost_krw if res.best else None,
        candidates=[DecisionTimeCandidate(**c.model_dump()) for c in res.candidates],
        assumptions=res.assumptions, missing_info=res.missing_info, reasoning=res.reasoning, record=rec)


def calc_impact(args: ReservationIdIn) -> ImpactOut:
    """참석·조건 변경이 같은 여행 예약에 주는 영향 계산  (관련: T11, T12, T13, T18)

    같은 trip_id 의 예약만 대상이다. 호출자가 접근할 수 없는 예약은 목록·문구에서 뺀다.
    """
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(ImpactOut, "calc_impact", args, code)
    ds = get_data_source()
    trip = ds.trip_reservations(r.trip_id) if r.trip_id else []
    visible = [x for x in trip if _in_scope(ds, x, args.actor_id, args.room_id)]
    atts = ds.trip_attendances(r.trip_id) if r.trip_id else []
    conds = ds.trip_conditions(r.trip_id) if r.trip_id else []
    imp = impact_related(r, visible, atts, conds, buffer_minutes=_buffer_for(ds, r.trip_id))
    by_id = {x.id: x for x in visible + [r]}
    lines = []
    for it in imp.items:
        d = it.report.get(DecisionKind.KEEP) or it.report.get(DecisionKind.CANCEL)
        when = (f" (권장 {d.last_wait_at.strftime('%m/%d %H:%M')}, 마감 {d.deadline_at.strftime('%m/%d %H:%M')})"
                if d.last_wait_at and d.deadline_at else "")
        lines.append(f"{it.reservation_id} {it.name}: {it.outcome}{when}")
    rec = ExecutionRecord(
        tool="calc_impact", input_summary=f"reservation_id={r.id} trip_id={r.trip_id}", ok=True,
        after={"items": [i.model_dump(mode="json") for i in imp.items]},
        sources=[by_id[i.reservation_id].source for i in imp.items], actor_id=args.actor_id)
    decisions = [(it, d) for it in imp.items for d in it.report.decisions]
    # 같은 시각이면 참석자 답변에 달린 결정을 먼저 보여 준다.
    decisions.sort(key=lambda pair: (pair[1].last_wait_at is None, pair[1].last_wait_at,
                                     not bool(pair[1].depends_on)))
    ordered = [ImpactDecision(reservation_id=it.reservation_id, name=it.name, kind=d.kind.value,
                              label=d.label, last_wait_at=d.last_wait_at, deadline_at=d.deadline_at)
               for it, d in decisions]
    return ImpactOut(ordered_decisions=ordered, ok=True, conditions_met=imp.conditions_met, headcount_yes=imp.headcount_yes,
                     headcount_pending=imp.headcount_pending,
                     affected_reservation_ids=[i.reservation_id for i in imp.items],
                     recommendation=" / ".join(lines), record=rec)


def calc_travel_feasibility(args: TravelFeasibilityIn) -> TravelFeasibilityOut:
    """이동 시간 기반 도착 가능성 계산  (관련: T23, T24)

    이동 시간·허용 도착 시각이 없으면 0분 등으로 대체하지 않고 feasible=None, MISSING_INFO 로 답한다.
    제안 문구와 계산 근거는 record.after 에 싣는다(출력 스키마에 문구 필드가 없다).
    """
    r, code = _load(args.actor_id, args.reservation_id, args.room_id)
    if r is None:
        return _fail(TravelFeasibilityOut, "calc_travel_feasibility", args, code)
    ds = get_data_source()
    res = check_travel(r, args.origin, args.arrival_at, args.actor_id,
                       getattr(ds, "travel_lookup", None))
    ok = not res.missing_info
    msg = ("확인 필요: " + ", ".join(res.missing_info)) if res.missing_info else None
    rec = ExecutionRecord(
        tool="calc_travel_feasibility",
        input_summary=f"reservation_id={r.id} origin={args.origin} arrival_at={args.arrival_at.isoformat()}",
        ok=ok, error=msg, sources=[res.source] if res.source else [], actor_id=args.actor_id,
        after={"reasoning": res.reasoning, "suggestions": res.suggestions,
               "travel_minutes": res.travel_minutes, "extra_buffer_minutes": res.extra_buffer_minutes,
               "real_api": res.real_api})
    return TravelFeasibilityOut(
        ok=ok, error=msg, error_code=None if ok else ErrorCode.MISSING_INFO,
        expected_arrival=res.expected_arrival, arrival_deadline=res.arrival_deadline,
        margin_minutes=res.margin_minutes, feasible=res.feasible, missing_info=res.missing_info,
        travel_source=res.source, record=rec)


HANDLERS = {
    "calc_last_wait": calc_last_wait,
    "calc_cost": calc_cost,
    "compare_options": compare_options,
    "calc_impact": calc_impact,
    "recommend_decision_time": recommend_decision_time,
    "calc_travel_feasibility": calc_travel_feasibility,
}
