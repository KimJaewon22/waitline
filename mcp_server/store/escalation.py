"""응답 독촉 에스컬레이션 (미응답 단계적 안내).

단계
  1차 리마인드  : 기존 대기 작업이 보내는 `wait_unanswered` (tools._run_due_task)
  2차 강조      : 처리 권장 시각(무료 마감 - 여유시간)이 되면 방 전체에 한 번 더 강조 (`wait_escalation_emphasis`)
  3차 주최자 안내: 실제 무료 마감 시각이 되면 주최자에게만 미응답 현황 안내 (`wait_escalation_organizer`)

원칙
  - 어떤 단계도 참석 상태를 바꾸지 않는다. 자동 불참·자동 취소 처리는 없다 (T20~T22 와 같은 원칙).
  - 앞 단계가 실제로 방에 전달된(outbox state='delivered') 뒤에만 다음 단계를 만든다.
    따라서 T21 처럼 전달 전에 tick 을 반복·지연해도 1차 알림은 하나뿐이다.
  - 응답이 오면(미정이 아니면) 남은 단계는 만들지 않고 대기 중인 단계 알림은 접는다.
  - 단계별 키가 고정이라 tick 을 몇 번 돌려도 같은 단계는 한 번만 생성된다.
"""
from __future__ import annotations

import json
from datetime import datetime

from contracts import clock, dedupe
from contracts.models import Attendance, AttendanceStatus, LocationKind, WaitTaskStatus

from . import db
from .tools import _deadline_content, _member, _reservation, _room, _tasks, pending_user_ids

CARD_EMPHASIS = "wait_escalation_emphasis"
CARD_ORGANIZER = "wait_escalation_organizer"
STAGE_CARDS = {2: CARD_EMPHASIS, 3: CARD_ORGANIZER}


def stage_key(task, stage: int) -> str:
    return dedupe.notification_key(task.room_id, None, STAGE_CARDS[stage], task.reservation_id,
                                   f"{task.id}:stage{stage}")


def _enqueue(conn, task, stage, content, now) -> bool:
    payload = json.dumps({**content, "stage": stage, "card_type": STAGE_CARDS[stage]}, ensure_ascii=False)
    cur = conn.execute("INSERT OR IGNORE INTO notification_outbox VALUES (?,?,?,?,?,?,?)",
                       (stage_key(task, stage), task.id, task.room_id, task.reservation_id,
                        payload, "pending", now.isoformat()))
    return cur.rowcount > 0


def _first_stage_delivered(conn, task) -> bool:
    key = (task.payload or {}).get("notification_key")
    row = conn.execute("SELECT state FROM notification_outbox WHERE dedupe_key=?", (key,)).fetchone() if key else None
    return bool(row and row["state"] == "delivered")


def run_escalations() -> list[str]:
    """도래한 독촉 단계를 outbox 에 넣는다. 만든 단계 키 목록을 돌려준다 (재실행해도 중복 없음)."""
    now = clock.now()
    created: list[str] = []
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for task in _tasks(conn):
            if task.status != WaitTaskStatus.DONE or not task.target_user_id:
                continue  # 끝났거나(응답·종료) 아직 1차 전인 작업은 독촉하지 않는다.
            reservation = _reservation(conn, task.reservation_id)
            if (not reservation or reservation.location.kind != LocationKind.ROOM
                    or reservation.location.room_id != task.room_id):
                continue
            row = conn.execute("SELECT payload FROM attendances WHERE trip_id=? AND user_id=?",
                               (reservation.trip_id, task.target_user_id)).fetchone()
            attendance = Attendance.model_validate_json(row[0]) if row else None
            if attendance and attendance.status != AttendanceStatus.PENDING:
                continue  # 응답함: 남은 단계 없음 (대기 중 알림은 전달 직전 재확인에서 접힌다)
            if not _first_stage_delivered(conn, task):
                continue
            content = _deadline_content(reservation, now)
            if content["status"] == "condition_unknown" or not reservation.policy.registered:
                continue
            content["target_user_id"] = task.target_user_id
            recommended = clock.to_kst(datetime.fromisoformat(content["recommended_at"]))
            deadline = clock.to_kst(datetime.fromisoformat(content["deadline_at"]))
            if recommended <= now < deadline and _enqueue(conn, task, 2, content, now):
                created.append(stage_key(task, 2))
            if now >= deadline:
                room = _room(conn, task.room_id)
                organizer = None
                if room:
                    organizer = room.owner_id if room.owner_id in room.member_ids else (
                        room.member_ids[0] if room.member_ids else None)
                if organizer and _member(conn, organizer, task.room_id):
                    organizer_content = {**content, "organizer_id": organizer,
                                         "pending_user_ids": pending_user_ids(conn, reservation),
                                         "auto_absent_applied": False}
                    if _enqueue(conn, task, 3, organizer_content, now):
                        created.append(stage_key(task, 3))
    return created
