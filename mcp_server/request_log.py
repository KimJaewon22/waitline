"""도구 호출마다 빌더가 넘긴 세션·사용자 정보를 서버 로그 한 줄로 남긴다 (담당: 박창현).

B-4·P0-4 결정용 진단이다(팀장 결정: 도구는 추가하지 않고 로그로 확인).
대화마다 세션 값이 달라지는지, 계정마다 사용자 값이 달라지는지를 로그만 보고 비교할 수 있게 한다.

남기는 것
- 도구 이름, 요청 id, HTTP 경로, 헤더 이름 전체, MCP 요청 meta 의 키
- 값은 원문 대신 지문(`#` + 해시 8자 + 길이)만 남긴다. 같은 값이면 같은 지문이 나와 비교는 되지만,
  원문(이메일·이름·IP 등)은 로그에 남지 않는다. 지문 소금값은 프로세스마다 새로 만들므로
  비교는 같은 컨테이너(재시작 전) 로그끼리만 한다.
- 인증·쿠키·토큰처럼 보이는 이름의 값은 지문도 없이 길이만 남긴다.
- 내용이 정해진 일반 헤더(content-type, user-agent 등)는 원문을 남긴다.

남기지 않는 것: 도구 인자(사용자 대화·예약 내용), 응답.
끄려면 REQUEST_LOG=0. mcp 패키지는 호출 시점에만 import 한다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
from typing import Any, Dict, Optional

log = logging.getLogger("waitline.request")

ENV_SWITCH = "REQUEST_LOG"

_SENSITIVE = re.compile(r"authorization|cookie|token|secret|key|password|signature|credential|auth", re.I)

# 값이 사람·세션을 가리키지 않는 일반 헤더는 원문을 남긴다 (진단에 도움이 되고 개인정보가 아니다)
_PLAIN_HEADERS = frozenset({
    "accept", "accept-encoding", "accept-language", "connection", "content-length", "content-type",
    "host", "mcp-protocol-version", "user-agent", "x-forwarded-proto", "x-forwarded-port",
})

_SALT = secrets.token_bytes(16)


def enabled() -> bool:
    return os.getenv(ENV_SWITCH, "1").strip() != "0"


def fingerprint(value: Any) -> str:
    """원문 대신 남기는 지문. 같은 값(같은 프로세스)이면 같다."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(_SALT + text.encode("utf-8")).hexdigest()[:8]
    return f"#{digest}({len(text)}자)"


def _hidden(value: Any) -> str:
    return f"<가림: {len(str(value))}자>"


def summarize_headers(headers: Dict[str, str]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for name, value in headers.items():
        key = name.lower()
        if _SENSITIVE.search(key):
            out[key] = _hidden(value)
        elif key in _PLAIN_HEADERS:
            out[key] = value
        else:
            out[key] = fingerprint(value)
    return out


def summarize_mapping(value: Any) -> Any:
    """meta·query: 키 구조는 그대로, 값은 지문(민감 키는 길이만)."""
    if isinstance(value, dict):
        return {str(k): (_hidden(v) if _SENSITIVE.search(str(k)) else summarize_mapping(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [summarize_mapping(v) for v in value]
    if value is None:
        return None
    return fingerprint(value)


def collect(rc: Any) -> Dict[str, Any]:
    """MCP RequestContext 에서 로그에 남길 요약을 만든다. HTTP 가 아니면 headers 는 빈 값."""
    request = getattr(rc, "request", None)
    meta = getattr(rc, "meta", None)
    headers = dict(request.headers) if request is not None and hasattr(request, "headers") else {}
    query = dict(request.query_params) if request is not None and hasattr(request, "query_params") else {}
    meta_dict = meta.model_dump(mode="json", exclude_none=True) if meta is not None and hasattr(meta, "model_dump") else None
    session = headers.get("mcp-session-id")
    return {
        "request_id": str(getattr(rc, "request_id", "")),
        "path": str(request.url.path) if request is not None and hasattr(request, "url") else None,
        "mcp_session_id": fingerprint(session) if session else None,
        "headers": summarize_headers(headers),
        "query": summarize_mapping(query) if query else {},
        "meta": summarize_mapping(meta_dict) if meta_dict else None,
    }


def _current_request_context() -> Optional[Any]:
    try:
        from mcp.server.lowlevel.server import request_ctx
    except ImportError:  # pragma: no cover - mcp 가 없는 단위 테스트 환경
        return None
    try:
        return request_ctx.get()
    except LookupError:  # MCP 요청 밖(직접 호출·테스트)
        return None


def log_tool_call(tool: str) -> None:
    """도구 호출 1건을 로그 한 줄로 남긴다. 실패해도 도구 실행은 막지 않는다."""
    if not enabled():
        return
    try:
        rc = _current_request_context()
        if rc is None:
            return
        log.info("tool_call %s", json.dumps({"tool": tool, **collect(rc)}, ensure_ascii=False, sort_keys=True))
    except Exception:  # 진단 로그 때문에 도구가 실패하면 안 된다
        log.debug("요청 정보 로그를 남기지 못했습니다", exc_info=True)
