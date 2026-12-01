from tests.scenarios.store_cases import case_T26 as test_T26_access_control


def test_T26_web_mcp_actor_bound_to_session(monkeypatch):
    from fastapi.testclient import TestClient
    from contracts import seed
    from web.app import create_app

    monkeypatch.delenv("BE_MCP_TOKEN", raising=False)
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.get("/api/state")
        payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "get_reservation", "arguments": {"args": {
                "actor_id": seed.JISU, "room_id": None, "reservation_id": "R04"}}}}
        assert client.post("/mcp/", json=payload).status_code == 403
        client.cookies.clear()
        assert client.post("/mcp/", json=payload).status_code == 403
