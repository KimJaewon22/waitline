from tests.scenarios.store_cases import case_T07 as test_T07_move_personal_to_group


def test_T07_move_reconciles_pending_task(store_env):
    from datetime import timedelta
    from contracts import clock, seed
    from contracts.tool_specs import (CreateWaitTaskIn, ListWaitTasksIn, MoveLocationIn)
    from mcp_server.store import scheduler, tools

    task = tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01",
        reservation_id="R03", target_user_id=seed.MINSU,
        check_at=seed.BASE_TIME + timedelta(hours=1))).tasks[0]
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, room_id="G01",
        reservation_id="R03", to_room_id="G02")).ok
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    scheduler.tick()
    # The target is not in the family room; the old 제주방 task cannot notify it.
    from mcp_server.store import db
    from contracts.models import WaitTask
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM wait_tasks WHERE id=?", (task.id,)).fetchone()
        assert WaitTask.model_validate_json(row[0]).end_reason == "target_not_in_new_room"
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 0
