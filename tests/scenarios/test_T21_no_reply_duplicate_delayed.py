from tests.scenarios.store_cases import case_T21 as test_T21_no_reply_duplicate_delayed


def test_T21_delivery_rechecks_current_deadline(store_env):
    from datetime import timedelta
    from contracts import clock, seed
    from contracts.tool_specs import CreateWaitTaskIn, RunDueIn
    from mcp_server.store import db, tools

    tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01",
        reservation_id="R02", target_user_id=seed.MINSU,
        check_at=seed.BASE_TIME + timedelta(hours=1)))
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    tools.run_due_wait_tasks(RunDueIn(actor_id=seed.USER, room_id="G01"))
    key = tools.pending_notifications()[0]["dedupe_key"]
    clock.set_now(seed.BASE_TIME + timedelta(hours=2, minutes=5))
    prepared = tools.prepare_notification_delivery(key)
    assert prepared["content"]["status"] == "free_cancellation_ended"
    assert prepared["room_id"] == "G01"
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 0
    # A chat send is a separate integration step; acknowledge is called only
    # after that step succeeds, and repeat acknowledgements reuse one record.
    first = tools.acknowledge_notification_delivery(key)
    second = tools.acknowledge_notification_delivery(key)
    assert first.id == second.id and first.content["status"] == "free_cancellation_ended"


def test_T21_team_chat_delivers_outbox_once(store_env):
    from datetime import timedelta
    from contracts import clock, seed
    from contracts.tool_specs import CreateWaitTaskIn
    from mcp_server.chat.service import DemoState
    from mcp_server.store import db, scheduler, tools

    demo = DemoState(store_mode="team")
    tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01",
        reservation_id="R02", target_user_id=seed.MINSU,
        check_at=seed.BASE_TIME + timedelta(hours=1)))
    clock.set_now(seed.BASE_TIME + timedelta(hours=2, minutes=5))
    scheduler.tick()
    demo.deliver_wait_outbox()
    demo.deliver_wait_outbox()
    messages = demo.state(seed.USER, "G01")["messages"]
    assert len(messages) == 1
    assert "무료 취소 마감" in messages[0]["content"]["text"]
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 1
        assert conn.execute("SELECT state FROM notification_outbox").fetchone()[0] == "delivered"


def test_T21_team_web_clock_delivers_current_reminder(store_env, monkeypatch):
    from datetime import timedelta
    from fastapi.testclient import TestClient
    from contracts import seed
    from contracts.tool_specs import CreateWaitTaskIn
    from mcp_server.chat.service import demo
    from mcp_server.store import tools
    from web.app import create_app

    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.setenv("DB_PATH", str(store_env))
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        client.get("/api/state")
        client.post("/api/room", json={"room_id": "G01"})
        assert tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01",
            reservation_id="R02", target_user_id=seed.MINSU,
            check_at=seed.BASE_TIME + timedelta(hours=1))).ok
        result = client.post("/api/test/set-clock", json={"at":"2026-12-10T18:05:00"}).json()
        reminders = [m for m in result["messages"] if m["card_type"] == "wait_unanswered"]
        assert len(reminders) == 1 and "무료 취소 마감" in reminders[0]["text"]
        assert len([m for m in client.get("/api/state").json()["messages"]
                    if m["card_type"] == "wait_unanswered"]) == 1
