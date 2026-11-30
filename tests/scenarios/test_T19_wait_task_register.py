from tests.scenarios.store_cases import case_T19 as test_T19_wait_task_register


def test_T19_real_clock_scheduler(store_env):
    """One real minute with the scheduler loop, separate from simulated clock tests."""
    import threading
    import time
    from datetime import timedelta

    from contracts import clock, seed
    from contracts.tool_specs import CreateWaitTaskIn, ListWaitTasksIn
    from mcp_server.store import scheduler, tools

    clock.reset()
    due = clock.now() + timedelta(minutes=1)
    created = tools.create_wait_task(CreateWaitTaskIn(
        actor_id=seed.USER, room_id="G01", reservation_id="R02",
        target_user_id=seed.MINSU, check_at=due))
    assert created.ok
    stop = threading.Event()

    def loop():
        while not stop.is_set():
            scheduler.tick()
            stop.wait(0.2)

    worker = threading.Thread(target=loop, daemon=True)
    worker.start()
    try:
        until = time.monotonic() + 70
        while time.monotonic() < until:
            task = next(t for t in tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER,
                room_id="G01")).tasks if t.id == created.tasks[0].id)
            if task.status.value == "done":
                assert clock.now() >= due
                break
            time.sleep(0.2)
        else:
            raise AssertionError("scheduler did not run the one-minute task")
    finally:
        stop.set()
        worker.join(timeout=2)
