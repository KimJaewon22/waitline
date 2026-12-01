from tests.scenarios.store_cases import case_T10 as test_T10_name_collision_preview


def test_T10_team_web_preview_uses_live_candidates(store_env, monkeypatch):
    from datetime import date
    from fastapi.testclient import TestClient
    from contracts import seed
    from contracts.models import LocationKind, ManagedLocation, Source, SourceKind
    from contracts.tool_specs import MoveLocationIn, SaveReservationIn
    from mcp_server.chat.service import demo
    from mcp_server.store import tools
    from web.app import create_app

    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.setenv("DB_PATH", str(store_env))
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01")).ok
    other = seed.R01.model_copy(deep=True)
    other.id = "R07"
    other.location = ManagedLocation(kind=LocationKind.ROOM, room_id="G01")
    other.use_date = date(2026, 12, 25)
    other.vendor = "별도 업체"
    other.source = Source(kind=SourceKind.MANUAL, ref="R07-test", evidence="테스트")
    assert tools.save_reservation(SaveReservationIn(actor_id=seed.USER, room_id="G01", reservation=other)).ok
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.get("/api/state")
        client.post("/api/test/switch-user", json={"actor_id": seed.JISU})
        client.post("/api/room", json={"room_id": "G01"})
        candidates = client.post("/api/preview/chat", json={"text": "제주숙박"}).json()["candidates"]
        assert {r["id"] for r in candidates} == {"R01", "R07"}
        assert {r["use_date"] for r in candidates} == {"2026-12-20", "2026-12-25"}
        assert next(r for r in candidates if r["id"] == "R07")["vendor"] == "별도 업체"
        assert "R04" not in {r["id"] for r in candidates}
