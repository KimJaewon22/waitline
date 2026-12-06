"""도구 호출 진단 로그(B-4·P0-4): 원문 대신 지문만 남고, 인자·비밀값은 남지 않는다."""
import json
import logging

import pytest
from starlette.testclient import TestClient

from contracts import clock
from mcp_server import request_log
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.server import build_server, seed_if_empty
from mcp_server.store import db

MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
SECRET = "sk-fake-secret-value-1234"
CONVERSATION = "conv-abc-0001"
USER_EMAIL = "judge@example.com"


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.delenv("SEED_SCENARIO", raising=False)
    monkeypatch.delenv(request_log.ENV_SWITCH, raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "reqlog.sqlite"))
    previous = get_data_source()
    db.init_db()
    clock.reset()
    yield
    set_data_source(previous)
    clock.reset()


def _call(client, conversation, note_text="민수한테 비밀 이야기"):
    body = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
            "params": {"name": "get_context", "arguments": {"args": {"actor_id": "u_user"}},
                       "_meta": {"conversationId": conversation, "note": note_text}}}
    headers = {**MCP_HEADERS, "X-Api-Key": SECRET, "Authorization": f"Bearer {SECRET}",
               "X-Conversation-Id": conversation, "X-User-Email": USER_EMAIL}
    res = client.post("/mcp?session=" + conversation, json=body, headers=headers)
    assert res.status_code == 200
    return res


def _lines(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "waitline.request"]


def test_summarize_headers_hides_and_fingerprints():
    out = request_log.summarize_headers({"Authorization": "Bearer x", "X-Api-Key": SECRET,
                                         "Content-Type": "application/json", "X-Conversation-Id": CONVERSATION})
    assert out["authorization"] == "<가림: 8자>"
    assert out["x-api-key"].startswith("<가림")
    assert out["content-type"] == "application/json"
    assert out["x-conversation-id"].startswith("#") and CONVERSATION not in out["x-conversation-id"]
    assert request_log.fingerprint(CONVERSATION) == request_log.fingerprint(CONVERSATION)
    assert request_log.fingerprint(CONVERSATION) != request_log.fingerprint("conv-abc-0002")


def test_tool_call_logs_fingerprints_only(fresh_db, caplog):
    seed_if_empty()
    server = build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    caplog.set_level(logging.INFO, logger="waitline.request")
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        _call(client, CONVERSATION)
        _call(client, CONVERSATION)
        _call(client, "conv-other-0002")
    lines = _lines(caplog)
    assert len(lines) == 3
    text = "\n".join(lines)
    for raw in (SECRET, CONVERSATION, USER_EMAIL, "민수한테", "u_user"):
        assert raw not in text  # 비밀값·식별 원문·인자·meta 원문은 남지 않는다
    entries = [json.loads(line.split(" ", 1)[1]) for line in lines]
    assert all(e["tool"] == "get_context" for e in entries)
    first, second, other = entries
    assert first["headers"]["x-api-key"].startswith("<가림")
    # 같은 대화 값이면 같은 지문, 다른 대화면 다른 지문 → 로그만으로 세션 구분 여부를 판단할 수 있다
    assert first["headers"]["x-conversation-id"] == second["headers"]["x-conversation-id"]
    assert first["headers"]["x-conversation-id"] != other["headers"]["x-conversation-id"]
    assert first["meta"]["conversationId"] == second["meta"]["conversationId"] != other["meta"]["conversationId"]
    assert first["query"]["session"] == second["query"]["session"]


def test_health_requests_summary(fresh_db):
    """빌더에 로그 보기가 없어 /health?requests=1 로 요약을 읽는다. 원문 없이 지문·개수만."""
    from mcp_server.server import _add_health_route
    request_log.reset_summary()
    seed_if_empty()
    server = build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    _add_health_route(server)
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        plain = client.get("/health").json()
        _call(client, CONVERSATION)
        _call(client, CONVERSATION)
        _call(client, "conv-other-0002")
        res = client.get("/health?requests=1")
    assert "requests" not in plain  # 기본 점검 응답은 그대로
    text = res.text
    for raw in (SECRET, CONVERSATION, USER_EMAIL, "민수한테"):
        assert raw not in text
    s = res.json()["requests"]
    assert s["total_calls_since_start"] == 3 and s["kept"] == 3
    assert s["distinct"]["header:x-conversation-id"] == 2
    assert s["distinct"]["meta.conversationId"] == 2
    assert "header:x-api-key" not in s["distinct"]  # 가린 값은 비교 대상에서 뺀다
    first, second, other = s["recent"]
    assert first["tool"] == "get_context"
    assert first["values"]["header:x-conversation-id"] == second["values"]["header:x-conversation-id"]
    assert first["values"]["header:x-conversation-id"] != other["values"]["header:x-conversation-id"]


def test_summary_keeps_only_recent(monkeypatch):
    request_log.reset_summary()
    for i in range(request_log.RECENT_LIMIT + 5):
        request_log._remember("get_context", {"headers": {"x-c": request_log.fingerprint(str(i))}})
    s = request_log.summary()
    assert s["kept"] == request_log.RECENT_LIMIT and s["total_calls_since_start"] == request_log.RECENT_LIMIT + 5
    request_log.reset_summary()


def test_request_log_can_be_turned_off(fresh_db, caplog, monkeypatch):
    monkeypatch.setenv(request_log.ENV_SWITCH, "0")
    seed_if_empty()
    server = build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    caplog.set_level(logging.INFO, logger="waitline.request")
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        _call(client, CONVERSATION)
    assert _lines(caplog) == []


def test_log_outside_mcp_request_is_silent(caplog):
    caplog.set_level(logging.INFO, logger="waitline.request")
    request_log.log_tool_call("get_context")  # MCP 요청 밖(직접 호출)에서는 아무것도 남기지 않는다
    assert _lines(caplog) == []
