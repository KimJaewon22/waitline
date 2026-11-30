"""extract 도구 묶음 (담당: 팀원1). 시그니처는 contracts/tool_specs.py 를 따른다. 구현은 TODO."""
from __future__ import annotations

from contracts.tool_specs import (
    ExtractIn,
    ExtractOut,
    ParseEventIn,
)


def extract_reservation(args: ExtractIn) -> ExtractOut:
    """이미지/PDF/텍스트에서 예약 초안과 근거 추출  (관련: T01, T02, T03, T04, T17)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("extract_reservation")


def parse_event(args: ParseEventIn) -> ExtractOut:
    """예약 이벤트·변경 통지를 예약 초안으로 해석  (관련: T05, T06, T17)"""
    # TODO: 구현 — 권한 검사·계산·저장은 코드로, 실행 내역(ExecutionRecord)을 남길 것
    raise NotImplementedError("parse_event")


HANDLERS = {
    "extract_reservation": extract_reservation,
    "parse_event": parse_event,
}
