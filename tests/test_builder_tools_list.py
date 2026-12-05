"""빌더 2차 반려 대응: 배포와 같은 서버 설정의 실제 tools/list 응답을 검사한다 (합성 데이터·임시 DB).

로컬 검증일 뿐이며 빌더 검수 통과를 뜻하지 않는다.
"""
import json
import re
import unicodedata

import pytest
from starlette.testclient import TestClient

from contracts import clock, seed
from contracts.tool_specs import TOOL_SPECS
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.server import build_server, seed_if_empty
from mcp_server.store import db

HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
FORBIDDEN = {"debug_request_info", "test_set_clock", "test_reset", "test_run_due_tasks", "test_inject_event"}
# 모델에 특정 호출을 강요하는 문구
COERCIVE = re.compile(r"가장 먼저|모든 질문|항상 부|반드시 (?:부|호출|쓴)|무조건|먼저 부른다|먼저 쓴다|"
                      r"\b(?:always|must call|first call)\b", re.I)
HIDDEN_FORMAT = {"Cf"}  # 제로폭·양방향 제어 등 서식 문자 (ZWSP U+200B, RLO U+202E, BOM 등)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.delenv("SEED_SCENARIO", raising=False)
    monkeypatch.delenv("BUILDER_ACTOR_ID", raising=False)
    monkeypatch.setenv("DB_PATH", str(tmp_path / "builder.sqlite"))
    previous = get_data_source()
    db.init_db()
    clock.reset()
    seed_if_empty()
    yield build_server(host="0.0.0.0", stateless_http=True, json_response=True)
    set_data_source(previous)
    clock.reset()


def _rpc(client, method, params=None, id_=1):
    body = {"jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params else {})}
    res = client.post("/mcp", json=body, headers=HEADERS)
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def listed(server):
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        yield client, _rpc(client, "tools/list")["result"]["tools"]


def test_no_diagnostic_or_test_tools_listed(listed):
    _, tools = listed
    assert FORBIDDEN.isdisjoint(t["name"] for t in tools)
    assert not [t["name"] for t in tools if t["name"].startswith(("test_", "debug_"))]
    assert {t["name"] for t in tools} == {s.name for s in TOOL_SPECS if s.exposed}


def test_every_public_tool_has_title_and_read_only_hint(listed):
    _, tools = listed
    assert tools
    for t in tools:
        ann = t.get("annotations") or {}
        assert t.get("title") and ann.get("title"), t["name"]
        assert isinstance(ann.get("readOnlyHint"), bool), t["name"]
        if ann["readOnlyHint"] is False:
            assert isinstance(ann.get("destructiveHint"), bool), t["name"]
        else:
            assert ann.get("destructiveHint") in (None, False), t["name"]


def test_annotation_classification_matches_handler_behaviour(listed):
    _, tools = listed
    ann = {t["name"]: t["annotations"] for t in tools}
    read_only = {"get_reservation", "list_reservations", "get_attendance", "get_conditions", "calc_last_wait",
                 "calc_cost", "compare_options", "calc_impact", "calc_travel_feasibility", "list_wait_tasks",
                 "get_context", "list_room_members", "search_reservations", "list_drafts"}
    writes = set(ann) - read_only
    assert {n for n in ann if ann[n]["readOnlyHint"]} == read_only
    # extract_reservation 은 초안을 보관소에 저장한다
    assert "extract_reservation" in writes
    destructive = {n for n in ann if ann[n].get("destructiveHint")}
    assert destructive == {"move_reservation", "send_card", "send_message", "discard_draft"}


def test_no_hidden_or_coercive_text_in_descriptions_and_schemas(listed):
    _, tools = listed
    for t in tools:
        text = json.dumps({"description": t["description"], "inputSchema": t["inputSchema"],
                           "title": t["title"]}, ensure_ascii=False)
        bad = [c for c in text if unicodedata.category(c) in HIDDEN_FORMAT]
        assert not bad, f"{t['name']}: 숨은 서식 문자 {[hex(ord(c)) for c in bad]}"
        assert "<!--" not in text and "-->" not in text, t["name"]
        assert not re.search(r"(?:[A-Za-z0-9+/]{40,}={0,2})|%[0-9A-Fa-f]{2}%[0-9A-Fa-f]{2}|\\u[0-9a-fA-F]{4}|&#x?[0-9a-fA-F]+;",
                             text), f"{t['name']}: 인코딩된 문자열 의심"
        assert not COERCIVE.search(text), f"{t['name']}: 호출을 강요하는 문구 → {COERCIVE.search(text).group(0)}"


def test_get_context_description_states_function_and_when_to_use(listed):
    _, tools = listed
    desc = next(t["description"] for t in tools if t["name"] == "get_context")
    assert "가장 먼저" not in desc and "모든 질문" not in desc
    assert "현재 시각" in desc and "상대 날짜" in desc


@pytest.mark.parametrize("name", sorted(FORBIDDEN))
def test_forbidden_tools_cannot_be_called_on_deployed_server(listed, name):
    client, _ = listed
    out = _rpc(client, "tools/call", {"name": name, "arguments": {"args": {"actor_id": seed.USER}}}, id_=2)
    result = out.get("result") or {}
    assert out.get("error") or result.get("isError"), out
    assert "ok" not in json.dumps(result.get("structuredContent") or {})


def test_legacy_debug_env_does_not_revive_debug_tool(server, monkeypatch):
    monkeypatch.setenv("MCP_DEBUG_TOOL", "1")
    with TestClient(server.streamable_http_app(), base_url="http://builder.example.com") as client:
        names = {t["name"] for t in _rpc(client, "tools/list")["result"]["tools"]}
    assert "debug_request_info" not in names
    import mcp_server.server as srv
    assert not hasattr(srv, "debug_tool")
    from pathlib import Path
    assert not (Path(srv.__file__).parent / "debug_tool.py").exists()


def test_representative_read_calc_and_write_tools_still_work(listed):
    client, _ = listed

    def call(name, **fields):
        out = _rpc(client, "tools/call", {"name": name, "arguments": {"args": {"actor_id": seed.USER, **fields}}}, id_=3)
        result = out["result"]
        assert not result.get("isError"), out
        return result.get("structuredContent") or json.loads(result["content"][0]["text"])

    assert call("get_context")["ok"]
    rows = call("list_reservations")["reservations"]
    assert rows
    rid = rows[0]["id"]
    assert call("get_reservation", reservation_id=rid)["ok"]
    assert call("calc_last_wait", reservation_id="R02")["ok"]
    note = call("record_reservation_action", reservation_id="R04", kind="cancel_intent", note="합성 데이터 확인")
    assert note["ok"], note.get("error")
    assert note["action"]["kind"] == "cancel_intent"
