from tests.scenarios.store_cases import case_T20 as test_T20_reply_ends_task


def test_T20_reply_cancels_queued_notification(store_env):
    from datetime import timedelta
    from contracts import clock, seed
    from contracts.models import AttendanceStatus
    from contracts.tool_specs import CreateWaitTaskIn, RecordAttendanceIn, RunDueIn
    from mcp_server.store import db, tools

    task = tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01",
        reservation_id="R02", target_user_id=seed.MINSU,
        check_at=seed.BASE_TIME + timedelta(hours=1))).tasks[0]
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    tools.run_due_wait_tasks(RunDueIn(actor_id=seed.USER, room_id="G01"))
    queued = tools.pending_notifications()
    assert len(queued) == 1
    assert tools.record_attendance(RecordAttendanceIn(actor_id=seed.MINSU, room_id="G01",
        trip_id=seed.TRIP_JEJU, user_id=seed.MINSU, status=AttendanceStatus.YES)).ok
    assert tools.prepare_notification_delivery(queued[0]["dedupe_key"]) is None
    with db.connect() as conn:
        row = conn.execute("SELECT state FROM notification_outbox WHERE task_id=?", (task.id,)).fetchone()
        assert row[0] == "cancelled"
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 0
