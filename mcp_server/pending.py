"""아직 구현되지 않은 새 도구의 자리. 실제 구현이 각 모듈 HANDLERS 에 생기면 그쪽이 우선한다.

계약(contracts/tool_specs.py)에는 있지만 핸들러가 없는 도구가 서버 시작을 막지 않게 하고,
호출되면 성공으로 보이지 않고 TOOL_FAILURE("준비 중")를 돌려준다. 구현이 끝난 도구는 PENDING 에서 자동으로 빠진다.
"""
from __future__ import annotations

from typing import Callable, Dict

from contracts.execution_log import ExecutionRecord
from contracts.tool_specs import TOOL_SPECS, ErrorCode, ToolSpec

# 다른 이름의 기존 핸들러를 그대로 쓰는 도구 (이름만 바뀐 것)
ALIASES: Dict[str, str] = {"test_inject_event": "inject_mock_event"}


def _make(spec: ToolSpec) -> Callable:
    def handler(args):
        message = f"{spec.name} 기능은 준비 중입니다."
        record = ExecutionRecord(tool=spec.name, input_summary="준비 중", actor_id=args.actor_id, ok=False, error=message)
        return spec.output_model(ok=False, error=message, error_code=ErrorCode.TOOL_FAILURE, record=record)
    handler.__name__ = spec.name
    return handler


def placeholders(existing: Dict[str, Callable]) -> Dict[str, Callable]:
    out: Dict[str, Callable] = {}
    for spec in TOOL_SPECS:
        if spec.name in existing:
            continue
        target = ALIASES.get(spec.name)
        out[spec.name] = existing[target] if target in existing else _make(spec)
    return out
