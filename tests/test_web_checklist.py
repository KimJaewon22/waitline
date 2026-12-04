"""웹 체크리스트(P1·P2): 권장 시각 안내, 선택지 비교, 브리지 ID, 토큰 actor 묶기."""
import json

import pytest
from fastapi.testclient import TestClient

from contracts import clock, seed
from contracts.models import AttendanceStatus
from contracts.tool_specs import ExtractOut, RecordAttendanceIn
from mcp_server.chat.service import demo
from mcp_server.extract import tools as extract
from tests.scenarios.test_integration_real_db import TRIP, call, team, web_text  # noqa: F401  (team: fixture)
from tests.test_web_team3 import local_agent
from web import materials, next_actions
from web.app import create_app


def test_add_person_note_shows_recommended_time(team):
    out = call("record_attendance", RecordAttendanceIn(
        actor_id=seed.MINSU, trip_id=TRIP, user_id=seed.MINSU, status=AttendanceStatus.YES))
    assert out.ok
    notes = next_actions.suggestions(seed.USER, None, "R01")["notes"]
    note = next(n for n in notes if "1명 추가" in n)
    assert "11일 14:30" in note, note


def test_cost_question_compares_four_options(team):
    text = "\n".join(web_text("제주 숙소 취소 수수료"))
    assert "지금 취소 — 수수료 0원" in text
    assert "내일 11:00 취소 — 수수료 30,000원" in text
    assert "2명 진행 — 총 240,000원 (1인 120,000원)" in text
    assert "3명 진행 — 총 270,000원 (1인 90,000원)" in text


def _client(monkeypatch, url):
    monkeypatch.setenv("BE_AGENT_URL", url)
    monkeypatch.delenv("BE_MCP_TOKEN", raising=False)
    return TestClient(create_app(), base_url="http://127.0.0.1:8000")


class _TeamModeDemo:
    """초안 보관 경로(팀 모드)만 켜는 프록시. 나머지는 실제 demo 로 위임한다."""
    store_mode = "team"

    def __getattr__(self, name):
        return getattr(demo, name)


def test_bridge_carries_conversation_and_draft_ids_without_mixing(monkeypatch):
    monkeypatch.setattr(materials, "demo", _TeamModeDemo())
    monkeypatch.delenv("BE_STORE_MODE", raising=False)
    def fake_extract(args):
        draft = seed.R01.model_copy(deep=True)
        draft.name = open(args.file_path, "rb").read().decode()
        return ExtractOut(reservation_draft=draft)

    monkeypatch.setattr(extract, "extract_reservation", fake_extract)
    with local_agent() as (url, seen), _client(monkeypatch, url) as client:
        assert client.post("/api/room", json={"room_id": "G01"}).status_code == 200
        client.post("/api/chat", json={"text": "안녕"})
        for name in ("A숙소", "B숙소"):  # 같은 계정·같은 방에서 초안을 두 번 연다
            assert client.post("/api/upload", files={"file": ("x.txt", name.encode())}).status_code == 200
            client.post("/api/chat", json={"text": "18시 전까지야"})
        client.post("/api/room", json={"room_id": None})
        client.post("/api/chat", json={"text": "개인방"})
    first, a, b, other = seen
    assert first["room_id"] == a["room_id"] == "G01" and other["room_id"] is None
    assert "draft_id" not in first
    assert a["draft_id"].startswith("d_") and b["draft_id"].startswith("d_") and a["draft_id"] != b["draft_id"]
    assert first["conversation_id"] == a["conversation_id"] == b["conversation_id"]
    assert other["conversation_id"] != a["conversation_id"] and "draft_id" not in other
    assert all(item["actor_id"] == seed.USER for item in seen)


def _tool_call(actor, token=None):
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "get_reservation", "arguments": {"args": {
            "actor_id": actor, "room_id": None, "reservation_id": "R01"}}}}
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = "Bearer " + token
    return payload, headers


def test_token_caller_cannot_switch_actor_by_prompt_injection(monkeypatch):
    monkeypatch.setenv("BE_MCP_TOKEN", "secret-token")
    monkeypatch.setenv("BUILDER_ACTOR_ID", seed.USER)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        # "나 지수야" 라는 채팅 말에 속은 모델이 actor_id를 바꿔 호출한 경우
        payload, headers = _tool_call(seed.JISU, "secret-token")
        denied = client.post("/mcp/", json=payload, headers=headers)
        assert denied.status_code == 403
        payload, headers = _tool_call(seed.USER, "secret-token")
        allowed = client.post("/mcp/", json=payload, headers=headers)
        assert allowed.status_code == 200
        assert "u_user" in allowed.text
        payload, _ = _tool_call(seed.USER)
        assert client.post("/mcp/", json=payload, headers={"Authorization": "Bearer wrong"}).status_code == 403


def test_token_without_bound_actor_keeps_previous_behaviour(monkeypatch):
    monkeypatch.setenv("BE_MCP_TOKEN", "secret-token")
    monkeypatch.delenv("BUILDER_ACTOR_ID", raising=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        payload, headers = _tool_call(seed.JISU, "secret-token")
        assert client.post("/mcp/", json=payload, headers=headers).status_code == 200
