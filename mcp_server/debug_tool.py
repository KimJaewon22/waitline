"""R1 전용 임시 진단 도구 debug_request_info (담당: 박창현).

빌더가 MCP 호출에 어떤 HTTP 헤더·세션 정보·사용자 정보를 실어 보내는지 확인해
B-4(actor_id)와 P0-4(심사위원별 데이터 분리)를 결정하기 위한 도구다.

- 계약(contracts)에는 넣지 않는다. MCP_DEBUG_TOOL=1 일 때만 serve() 가 등록한다.
- R2 전에 이 파일과 server.py 의 등록 부분을 삭제하고, R2 배포 뒤 tools/list 에 없는지 확인한다.
- 인증·쿠키·토큰처럼 보이는 헤더 값은 돌려주지 않고 길이만 알려 준다.

FastMCP 가 Context 주입을 알아보도록 이 파일에는 `from __future__ import annotations` 를 쓰지 않는다.
"""
import re
from typing import Any, Dict

TOOL_NAME = "debug_request_info"

_SENSITIVE = re.compile(r"authorization|cookie|token|secret|key|password|signature|credential", re.I)


def mask_headers(headers: Dict[str, str]) -> Dict[str, str]:
    """민감해 보이는 헤더 값은 '<가림: N자>' 로 바꾼다. 헤더 이름은 그대로 둔다."""
    return {name: (f"<가림: {len(value)}자>" if _SENSITIVE.search(name) else value)
            for name, value in headers.items()}


def mask_metadata(value: Any) -> Any:
    """Query/meta may contain credentials too, including nested maps and lists."""
    if isinstance(value, dict):
        return {name: ("<가림>" if _SENSITIVE.search(str(name)) else mask_metadata(item))
                for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [mask_metadata(item) for item in value]
    return value


def collect(ctx: Any, note: str = "") -> Dict[str, Any]:
    """Context 에서 확인할 수 있는 요청 정보를 모은다 (HTTP 가 아니면 headers 는 빈 값)."""
    rc = getattr(ctx, "request_context", None) if ctx is not None else None
    request = getattr(rc, "request", None) if rc is not None else None
    meta = getattr(rc, "meta", None) if rc is not None else None
    headers = dict(request.headers) if request is not None and hasattr(request, "headers") else {}
    client = getattr(request, "client", None) if request is not None else None
    return {
        "warning": "R1 임시 진단 도구입니다. R2 전에 제거합니다.",
        "note": note,
        "http": request is not None,
        "method": getattr(request, "method", None),
        "path": str(request.url.path) if request is not None and hasattr(request, "url") else None,
        "query": mask_metadata(dict(request.query_params)) if request is not None and hasattr(request, "query_params") else {},
        "client_host": getattr(client, "host", None),
        "headers": mask_headers(headers),
        "mcp_session_id": headers.get("mcp-session-id"),
        "request_id": str(getattr(rc, "request_id", "")) if rc is not None else None,
        "meta": mask_metadata(meta.model_dump(mode="json", exclude_none=True)) if meta is not None and hasattr(meta, "model_dump") else None,
    }


def register(server) -> None:
    from mcp.server.fastmcp import Context

    @server.tool(name=TOOL_NAME, description=(
        "[R1 임시 진단용, 심사 기능 아님] 이 MCP 서버가 받은 HTTP 헤더(민감 값은 가림)·세션 ID·요청 메타·인자를 "
        "그대로 돌려준다. 빌더가 사용자·세션 정보를 넘기는지 확인할 때만 쓴다."))
    def debug_request_info(ctx: Context, note: str = "") -> dict:
        return collect(ctx, note)
