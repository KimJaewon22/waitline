"""calc 도구 묶음 (담당: 팀장). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""
from __future__ import annotations

from contracts.tool_specs import (
    CompareOptionsIn,
    CompareOptionsOut,
    CostIn,
    CostOut,
    ImpactOut,
    LastWaitIn,
    LastWaitOut,
    ReservationIdIn,
    TravelFeasibilityIn,
    TravelFeasibilityOut,
)


def calc_last_wait(args: LastWaitIn) -> LastWaitOut:
    """결정 항목별 실제 마감·권장 처리 시각 계산  (관련: T12, T13, T15, T16, T17)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("calc_last_wait")


def calc_cost(args: CostIn) -> CostOut:
    """특정 시점의 취소·변경 비용 계산  (관련: T14, T15)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("calc_cost")


def compare_options(args: CompareOptionsIn) -> CompareOptionsOut:
    """선택지별 비용 비교(읽기 전용)  (관련: T14)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("compare_options")


def calc_impact(args: ReservationIdIn) -> ImpactOut:
    """참석·조건 변경이 같은 여행 예약에 주는 영향 계산  (관련: T11, T12, T13, T18)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("calc_impact")


def calc_travel_feasibility(args: TravelFeasibilityIn) -> TravelFeasibilityOut:
    """이동 시간 기반 도착 가능성 계산  (관련: T23, T24)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("calc_travel_feasibility")


HANDLERS = {
    "calc_last_wait": calc_last_wait,
    "calc_cost": calc_cost,
    "compare_options": compare_options,
    "calc_impact": calc_impact,
    "calc_travel_feasibility": calc_travel_feasibility,
}
