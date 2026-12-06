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

빌더 화면에는 컨테이너 로그를 보는 곳이 없어서, 같은 내용을 최근 50건만 메모리에 두고
GET /health?requests=1 로 요약을 읽는다(운영 주소는 빌더 API 키 필요). 여기에도 원문은 없다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime
from typing import Any, Dict, Optional

from contracts.clock import KST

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


RECENT_LIMIT = 50  # 요약에 보관하는 최근 호출 수 (메모리에만, 재시작하면 비워진다)

_recent: "deque[Dict[str, Any]]" = deque(maxlen=RECENT_LIMIT)
_recent_lock = threading.Lock()
_total_calls = 0


def _identity_values(entry: Dict[str, Any]) -> Dict[str, str]:
    """비교 대상 값만 고른다: 지문이 된 헤더·세션·meta·query. 일반 헤더(원문)와 가린 값은 제외."""
    out: Dict[str, str] = {}
    for name, value in (entry.get("headers") or {}).items():
        if isinstance(value, str) and value.startswith("#"):
            out[f"header:{name}"] = value
    if entry.get("mcp_session_id"):
        out["mcp_session_id"] = entry["mcp_session_id"]

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}.{k}", v)
        elif isinstance(value, list):
            out[prefix] = fingerprint(value)
        elif isinstance(value, str) and value.startswith("#"):
            out[prefix] = value

    walk("meta", entry.get("meta") or {})
    walk("query", entry.get("query") or {})
    return out


def _remember(tool: str, entry: Dict[str, Any]) -> None:
    global _total_calls
    # 기록 시각은 실제 시각(테스트 시계 12/10 16:00 고정과 무관). 대화 구분을 시간순으로 보기 위함
    # (clock.now() 는 고정 테스트 시각이라 쓰지 않는다)
    item = {"at": datetime.fromtimestamp(time.time(), KST).isoformat(timespec="seconds"), "tool": tool,
            "values": _identity_values(entry)}
    with _recent_lock:
        _total_calls += 1
        _recent.append(item)


def summary() -> Dict[str, Any]:
    """GET /health?requests=1 에 붙는 요약. 원문 없이 지문·개수만 돌려준다.

    distinct: 최근 호출에서 항목별 서로 다른 값 개수 (1이면 모든 호출이 같은 값 = 대화를 구분하지 못함)
    recent: 최근 호출(오래된 것부터) 시각·도구·항목별 지문 — 같은 대화끼리 같은지, 새 대화에서 바뀌는지 비교
    """
    with _recent_lock:
        recent = list(_recent)
        total = _total_calls
    distinct: Dict[str, int] = {}
    for item in recent:
        for key in item["values"]:
            distinct[key] = 0
    for key in distinct:
        distinct[key] = len({item["values"].get(key) for item in recent if key in item["values"]})
    return {"enabled": enabled(), "total_calls_since_start": total, "kept": len(recent),
            "distinct": dict(sorted(distinct.items())), "recent": recent}


def reset_summary() -> None:
    """테스트용."""
    global _total_calls
    with _recent_lock:
        _recent.clear()
        _total_calls = 0


def log_tool_call(tool: str) -> None:
    """도구 호출 1건을 로그 한 줄로 남기고 요약에 더한다. 실패해도 도구 실행은 막지 않는다."""
    if not enabled():
        return
    try:
        rc = _current_request_context()
        if rc is None:
            return
        entry = collect(rc)
        log.info("tool_call %s", json.dumps({"tool": tool, **entry}, ensure_ascii=False, sort_keys=True))
        _remember(tool, entry)
    except Exception:  # 진단 로그 때문에 도구가 실패하면 안 된다
        log.debug("요청 정보 로그를 남기지 못했습니다", exc_info=True)
