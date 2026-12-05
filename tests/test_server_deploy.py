"""빌더 배포용 서버 진입점 (B-1 Host 보호, B-3 빈 DB 시드, R1 진단 도구, 스케줄러 잠금)."""
import json
import os
import sqlite3

import pytest
from starlette.testclient import TestClient

from contracts import clock, seed
from mcp_server import debug_tool
from mcp_server import server as server_mod
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.server import _add_health_route, build_server, seed_if_empty
from mcp_server.store import db, scheduler

LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
MCP_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.delenv("SEED_SCENARIO", raising=False)
    # build_server() 가 init_db() 를 다시 부르므로 DB_PATH 로 같은 파일을 가리키게 한다
    monkeypatch.setenv("DB_PATH", str(tmp_path / "deploy.sqlite"))
    previous = get_data_source()
    db.init_db()
    clock.reset()
    yield
    set_data_source(previous)
    clock.reset()


def _reservation_ids():
    with db.connect() as conn:
        return sorted(row[0] for row in conn.execute("SELECT id FROM reservations"))


def test_seed_if_empty_puts_scenario_4_1_once(fresh_db):
    assert db.is_empty()
    assert seed_if_empty() is True
    assert _reservation_ids() == ["R02", "R03", "R04", "R05"]  # 기획서 4.1(1): R01 없는 4건
    assert db.load_clock_override() == seed.BASE_TIME
    # 이미 데이터가 있으면 다시 넣지 않는다 (재시작해도 심사 중 상태 유지)
    with db.connect() as conn:
        conn.execute("DELETE FROM reservations WHERE id='R05'")
    assert seed_if_empty() is False
    assert _reservation_ids() == ["R02", "R03", "R04"]


def test_seed_scenario_env(fresh_db, monkeypatch):
    monkeypatch.setenv("SEED_SCENARIO", "5.x")
    assert seed_if_empty() is True
    assert "R01" in _reservation_ids()


def test_seed_unknown_scenario_stops_start(fresh_db, monkeypatch):
    monkeypatch.setenv("SEED_SCENARIO", "없음")
    with pytest.raises(ValueError):
        seed_if_empty()


def test_counts(fresh_db):
    seed_if_empty()
    assert db.counts() == {"users": len(seed.USERS), "rooms": len(seed.ROOMS), "reservations": 4, "wait_tasks": 0}


def test_default_host_keeps_localhost_only_protection(fresh_db):
    """FastMCP 기본 host(127.0.0.1)는 Host 헤더를 localhost 로 제한한다. 빌더 배포에는 쓰면 안 된다."""
    server = build_server(stateless_http=True, json_response=True)
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        res = client.post("/mcp", json=LIST_TOOLS, headers=MCP_HEADERS)
    assert res.status_code == 421


def test_public_host_accepts_any_host_header_and_health(fresh_db):
    seed_if_empty()
    server = build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    _add_health_route(server)
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        res = client.post("/mcp", json=LIST_TOOLS, headers=MCP_HEADERS)
        assert res.status_code == 200
        names = {t["name"] for t in res.json()["result"]["tools"]}
        assert "list_reservations" in names
        assert debug_tool.TOOL_NAME not in names  # 진단 도구는 기본으로 꺼져 있다
        health = client.get("/health").json()
    assert health["ok"] is True and health["reservations"] == 4


def test_debug_tool_masks_secrets(fresh_db):
    server = build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    debug_tool.register(server)
    call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": debug_tool.TOOL_NAME, "arguments": {"note": "r1"}}}
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        res = client.post("/mcp", json=call, headers={**MCP_HEADERS, "Authorization": "Bearer abcdef",
                                                      "X-User-Id": "judge-1"})
    result = res.json()["result"]
    info = (result.get("structuredContent") or {}).get("result") or json.loads(result["content"][0]["text"])
    assert info["http"] is True and info["note"] == "r1"
    assert info["headers"]["authorization"] == "<가림: 13자>"
    assert info["headers"]["x-user-id"] == "judge-1"
    assert "abcdef" not in res.text


def test_mask_headers():
    masked = debug_tool.mask_headers({"Cookie": "a=b", "X-Api-Key": "k", "X-Session": "s1"})
    assert masked == {"Cookie": "<가림: 3자>", "X-Api-Key": "<가림: 1자>", "X-Session": "s1"}


def test_debug_tool_masks_query_and_nested_metadata(fresh_db):
    from types import SimpleNamespace
    from starlette.requests import Request

    request = Request({"type": "http", "method": "POST", "path": "/mcp",
                       "query_string": b"access_token=fake-query-secret&conversation_id=conversation-a",
                       "headers": [], "server": ("localhost", 8000), "scheme": "http"})
    metadata = {"trace": [{"credentials": {"password": "fake-meta-secret"}}],
                "session_id": "session-a"}
    context = SimpleNamespace(request_context=SimpleNamespace(
        request=request, request_id="request-a",
        meta=SimpleNamespace(model_dump=lambda **kwargs: metadata)))
    info = debug_tool.collect(context)
    assert info["query"]["access_token"] == "<가림>"
    assert info["query"]["conversation_id"] == "conversation-a"
    assert info["meta"]["trace"][0]["credentials"] == "<가림>"
    assert info["meta"]["session_id"] == "session-a"
    assert "fake-query-secret" not in json.dumps(info)
    assert "fake-meta-secret" not in json.dumps(info)


def test_tick_is_serialized(monkeypatch):
    """백그라운드 스레드와 test_set_clock 의 tick 이 겹치지 않는다."""
    seen = []
    monkeypatch.setattr(scheduler, "_tick", lambda: seen.append(scheduler._tick_lock._is_owned()))
    scheduler.tick()
    assert seen == [True]


# ---- R1 반려 대응: 빌더 실행 조건(플랫폼 PORT, 쓰기 불가 DB_PATH)에서도 8000 에서 뜬다 ----

def test_listen_port_ignores_platform_port(monkeypatch):
    monkeypatch.delenv("MCP_PORT", raising=False)
    monkeypatch.setenv("PORT", "8080")  # 플랫폼이 넣어도 등록한 8000 에서 대기
    assert server_mod.listen_port() == 8000
    monkeypatch.setenv("MCP_PORT", "9001")
    assert server_mod.listen_port() == 9001
    monkeypatch.setenv("MCP_PORT", "abc")
    assert server_mod.listen_port() == 8000


def test_resolve_db_path_keeps_writable_path(tmp_path, monkeypatch):
    wanted = tmp_path / "var" / "data.db"
    monkeypatch.setenv("DB_PATH", str(wanted))
    assert server_mod.resolve_db_path() == str(wanted)
    conn = sqlite3.connect(wanted)
    try:  # 확인용 테이블은 남지 않는다
        assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []
    finally:
        conn.close()


def test_resolve_db_path_falls_back_when_unwritable(tmp_path, monkeypatch):
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")  # 파일 아래에는 폴더를 만들 수 없다 → 쓰기 불가 DB_PATH
    monkeypatch.setenv("DB_PATH", str(blocker / "data.db"))
    monkeypatch.setattr(server_mod.tempfile, "gettempdir", lambda: str(tmp_path / "tmp"))
    expected = tmp_path / "tmp" / "waitline" / "data.db"
    assert server_mod.resolve_db_path() == str(expected)
    assert os.environ["DB_PATH"] == str(expected)  # init_db() 가 이 값을 읽는다
    monkeypatch.setattr(db, "_path", db._path)  # 다른 테스트의 DB 경로를 되돌린다
    db.init_db()
    assert db._path == expected


def test_resolve_db_path_survives_missing_tempdir(tmp_path, monkeypatch):
    """임시 폴더가 하나도 없어 gettempdir() 가 예외를 내도 시작을 멈추지 않는다."""
    blocker = tmp_path / "not_a_dir"
    blocker.write_text("x")
    monkeypatch.setenv("DB_PATH", str(blocker / "data.db"))

    def no_tempdir():
        raise FileNotFoundError("No usable temporary directory found")
    monkeypatch.setattr(server_mod.tempfile, "gettempdir", no_tempdir)
    shm = tmp_path / "shm" / "waitline" / "data.db"  # 실제 /dev/shm 대신
    monkeypatch.setattr(server_mod, "SHM_DB_PATH", shm)
    assert server_mod.resolve_db_path() == str(shm)
