"""Clock-driven scheduler entry point for the persistent wait-task queue."""
from __future__ import annotations

import logging
import time

from contracts import clock
from contracts.models import Room
from contracts.tool_specs import RunDueIn

from . import db, escalation
from .tools import run_due_wait_tasks

log = logging.getLogger(__name__)


def tick() -> None:
    """현재 시각(clock)에 도래한 WaitTask 를 처리한다. 시각 변경 시 즉시 호출 가능해야 한다."""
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


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    db.init_db()
    run_forever()
