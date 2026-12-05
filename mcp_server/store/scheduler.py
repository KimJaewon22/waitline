"""Clock-driven scheduler entry point for the persistent wait-task queue."""
from __future__ import annotations

import logging
import threading
import time

from contracts import clock
from contracts.models import Room
from contracts.tool_specs import RunDueIn

from . import db, escalation
from .tools import run_due_wait_tasks

log = logging.getLogger(__name__)

# 백그라운드 스레드와 test_set_clock 이 같은 프로세스에서 동시에 tick 하지 않게 한다.
_tick_lock = threading.RLock()


def tick() -> None:
    """현재 시각(clock)에 도래한 WaitTask 를 처리한다. 시각 변경 시 즉시 호출 가능해야 한다."""
    with _tick_lock:
        _tick()


def _tick() -> None:
    # The room owner is optional in the contract, so use the first room member as
    # the service caller. The handler still validates membership for every task.
    with db.connect() as conn:
        rooms = [Room.model_validate_json(row[0]) for row in conn.execute("SELECT payload FROM rooms")]
    for room in rooms:
        if room.member_ids:
            result = run_due_wait_tasks(RunDueIn(actor_id=room.member_ids[0], room_id=room.id))
            if not result.ok:
                log.warning("room %s: %s", room.id, result.error)
    # 1차 알림이 방에 전달된 뒤의 2차 강조·3차 주최자 안내. 자동 불참 처리는 하지 않는다.
    escalation.run_escalations()


def sync_clock() -> None:
    """Separate process only: follow the web test clock saved in the DB (real time if none)."""
    override = db.load_clock_override()
    if override is None:
        clock.reset()
    else:
        clock.set_now(override)


def run_forever(interval_seconds: float = 1.0) -> None:
    while True:
        sync_clock()
        try:
            tick()
        except Exception:  # keep the loop alive; failed tasks are stored as FAILED
            log.exception("scheduler tick failed")
        time.sleep(interval_seconds)


def _run_in_process(interval_seconds: float) -> None:
    """MCP 서버와 같은 프로세스용 루프. clock 을 도구와 공유하므로 매번 DB 시각을 다시 읽지 않는다.

    (sync_clock 을 매초 부르면 test_set_clock 이 clock 을 바꾼 직후 DB 에 저장하기 전에
    옛 시각으로 되돌려 놓을 수 있다. 시작 시각은 serve() 가 한 번 맞춘다.)
    """
    while True:
        try:
            tick()
        except Exception:  # keep the loop alive; failed tasks are stored as FAILED
            log.exception("scheduler tick failed")
        time.sleep(interval_seconds)


def start_in_background(interval_seconds: float = 1.0) -> threading.Thread:
    """서버 프로세스 안에서 스케줄러를 daemon 스레드로 띄운다 (컨테이너 하나 = 서버 하나)."""
    thread = threading.Thread(target=_run_in_process, args=(interval_seconds,), daemon=True,
                              name="wait-task-scheduler")
    thread.start()
    log.info("대기 작업 스케줄러를 백그라운드 스레드로 시작했습니다 (%.1f초 간격)", interval_seconds)
    return thread


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    db.init_db()
    run_forever()
