"""Room-scoped guidance and targeted F06 delivery."""
import pytest

from contracts import seed
from contracts.models import AttendanceStatus
from contracts.tool_specs import AttendanceOut
from mcp_server.chat.service import demo
from web import next_actions


@pytest.fixture(autouse=True)
def clean_chat():
    demo.reset()
    yield
    demo.reset()


def test_pending_member_and_private_guidance():
    result = next_actions.suggestions(seed.USER, "G01", "R02")
    assert result["pending"] == [{"id": seed.MINSU, "name": "민수"}]
    assert any("최소 3명" in note and "2명이 참석" in note for note in result["notes"])
    assert next_actions.suggestions(seed.USER, None, "R01")["pending"] == []
    assert next_actions.suggestions(seed.USER, None, "R02")["pending"] == []
    assert next_actions.suggestions(seed.MINSU, "G01", "R02")["pending"] == []


def test_requests_are_private_revalidated_and_idempotent(monkeypatch):
    first = next_actions.request_reply(seed.USER, "G01", "R02", seed.MINSU)
    again = next_actions.request_reply(seed.JISU, "G01", "R02", seed.MINSU)
    assert "요청했어요" in first and "이미" in again
    notified = demo.state(seed.MINSU, "G01")["messages"]
    assert len(notified) == 1 and "제주 체험" in notified[0]["content"]["text"]
    assert not demo.state(seed.JISU, "G01")["messages"]
    assert not demo.state(seed.MINSU, None)["messages"]
    yes = [a.model_copy(update={"status": AttendanceStatus.YES}) for a in seed.ATTENDANCES]
    monkeypatch.setattr(seed, "ATTENDANCES", yes)
    with pytest.raises(ValueError):
        next_actions.request_reply(seed.USER, "G01", "R02", seed.MINSU)
    assert len(demo.state(seed.MINSU, "G01")["messages"]) == 1
    private = next_actions.suggestions(seed.USER, None, "R01")
    assert any("1명 추가" in note for note in private["notes"])


def test_unauthorized_rooms_and_recipients():
    with pytest.raises(PermissionError):
        next_actions.suggestions(seed.USER, "G03", "R02")
    with pytest.raises(PermissionError):
        next_actions.suggestions(seed.JISU, None, "R01")
    for room, rid, target in [(None, "R01", seed.MINSU), (None, "R02", seed.MINSU),
                              ("G01", "R02", seed.MOM), ("G01", "R02", seed.JISU)]:
        with pytest.raises(ValueError):
            next_actions.request_reply(seed.USER, room, rid, target)


def test_team_attendance_uses_live_contract_and_exposes_missing_tools(monkeypatch):
    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.setattr(next_actions, "select_reservation", lambda *args: seed.R02.model_dump(mode="json"))
    requests = []

    def get_attendance(args):
        requests.append(args)
        return AttendanceOut(attendances=[row.model_copy(update={"status": AttendanceStatus.YES})
                                          for row in seed.ATTENDANCES])

    monkeypatch.setattr(next_actions.store, "get_attendance", get_attendance)
    result = next_actions.suggestions(seed.USER, "G01", "R02")
    assert result["pending"] == [] and "3명" in result["notes"][0]
    assert requests[0].room_id == "G01" and requests[0].actor_id == seed.USER

    def not_available(args):
        raise NotImplementedError

    monkeypatch.setattr(next_actions.store, "get_attendance", not_available)
    result = next_actions.suggestions(seed.USER, "G01", "R02")
    assert not result["pending"] and "연결" in result["notes"][0]
    with pytest.raises(ValueError, match="연결"):
        next_actions.request_reply(seed.USER, "G01", "R02", seed.MINSU)
