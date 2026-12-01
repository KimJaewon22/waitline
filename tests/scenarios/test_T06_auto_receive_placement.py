from tests.scenarios.store_cases import case_T06 as test_T06_auto_receive_placement


def test_T06_team_web_uses_real_store(store_env, monkeypatch):
    from fastapi.testclient import TestClient
    from contracts import seed
    from mcp_server.chat.service import demo
    from web.app import create_app

    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.setenv("DB_PATH", str(store_env))
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        assert len(client.get("/api/state").json()["reservations"]) == 5
        received = client.post("/api/test/inject-event").json()
        assert received["pending"][0]["id"] == "R06"
        assert client.post("/api/place", json={"reservation_id": "R06", "room_id": "G01"}).status_code == 200
        assert client.post("/api/test/inject-event").status_code == 200
        client.post("/api/test/switch-user", json={"actor_id": seed.JISU})
        shared = client.post("/api/room", json={"room_id": "G01"}).json()
        assert [r["id"] for r in shared["reservations"]].count("R06") == 1
