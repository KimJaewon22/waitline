"""응답 독촉 에스컬레이션: 1차 리마인드 -> 2차 강조 -> 주최자 현황 안내. 자동 불참 처리는 없다 (T20~T22 와 같은 원칙)."""
from datetime import timedelta

from contracts import clock, seed
from contracts.models import AttendanceStatus, WaitTaskStatus
from contracts.tool_specs import (CreateWaitTaskIn, EndWaitTaskIn, ListWaitTasksIn,
                                  RecordAttendanceIn, TripIdIn)
from mcp_server.chat.service import DemoState
from mcp_server.store import db, scheduler, tools


def at(**delta):
    clock.set_now(seed.BASE_TIME + timedelta(**delta))


def setup():
    demo = DemoState(store_mode="team")
    tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01", reservation_id="R02",
        target_user_id=seed.MINSU, check_at=seed.BASE_TIME + timedelta(hours=1)))
    return demo


def step(demo):
    scheduler.tick()
    demo.deliver_wait_outbox()


def cards(demo, actor=seed.USER):
    return [m["card_type"] for m in demo.state(actor, "G01")["messages"]
            if m["card_type"].startswith("wait_")]


def minsu_status():
    atts = tools.get_attendance(TripIdIn(actor_id=seed.USER, room_id="G01", trip_id=seed.TRIP_JEJU)).attendances
    return next(a for a in atts if a.user_id == seed.MINSU).status


def test_three_stages_in_order_without_duplicates(store_env):
    demo = setup()
    at(hours=1)  # 17:00
    for _ in range(3):
        step(demo)
    assert cards(demo) == ["wait_unanswered"]  # 17:30 전에는 2차가 없다
    at(hours=1, minutes=30)  # 17:30 권장 시각
    for _ in range(3):
        step(demo)
    assert cards(demo) == ["wait_unanswered", "wait_escalation_emphasis"]
    at(hours=2)  # 18:00 실제 마감
    for _ in range(3):
        step(demo)
    assert cards(demo) == ["wait_unanswered", "wait_escalation_emphasis", "wait_escalation_organizer"]
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 3


def test_organizer_notice_is_private_and_never_marks_absent(store_env):
    demo = setup()
    for delta in ({"hours": 1}, {"hours": 1, "minutes": 30}, {"hours": 2}, {"hours": 3}):
        at(**delta)
        step(demo)
    assert "wait_escalation_organizer" in cards(demo, seed.USER)
    assert "wait_escalation_organizer" not in cards(demo, seed.JISU)
    assert "wait_escalation_organizer" not in cards(demo, seed.MINSU)
    organizer = next(m for m in demo.state(seed.USER, "G01")["messages"]
                     if m["card_type"] == "wait_escalation_organizer")
    assert organizer["content"]["auto_absent_applied"] is False
    assert organizer["content"]["pending_user_ids"] == [seed.MINSU]
    # 자동 불참·취소 없음: 참석 상태는 미정 그대로, 대기 작업은 취소되지 않는다.
    assert minsu_status() == AttendanceStatus.PENDING
    task = tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks[0]
    assert task.status == WaitTaskStatus.DONE and task.end_reason is None


def test_reply_stops_further_stages(store_env):
    demo = setup()
    at(hours=1)
    step(demo)
    assert tools.record_attendance(RecordAttendanceIn(actor_id=seed.MINSU, room_id="G01",
        trip_id=seed.TRIP_JEJU, user_id=seed.MINSU, status=AttendanceStatus.YES)).ok
    for delta in ({"hours": 1, "minutes": 30}, {"hours": 2}):
        at(**delta)
        step(demo)
    assert cards(demo) == ["wait_unanswered"]
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notification_outbox WHERE state='pending'").fetchone()[0] == 0


def test_reply_after_queueing_cancels_stage_before_delivery(store_env):
    demo = setup()
    at(hours=1)
    step(demo)
    at(hours=1, minutes=30)
    scheduler.tick()  # 2차를 만들었지만 아직 전달 전
    assert len(tools.pending_notifications()) == 1
    tools.record_attendance(RecordAttendanceIn(actor_id=seed.MINSU, room_id="G01",
        trip_id=seed.TRIP_JEJU, user_id=seed.MINSU, status=AttendanceStatus.NO))
    demo.deliver_wait_outbox()
    assert cards(demo) == ["wait_unanswered"]


def test_late_first_run_has_no_stale_emphasis(store_env):
    """T21 지연 실행: 18:05 첫 실행이면 1차는 '이미 종료' 안내, 2차 강조는 건너뛰고 주최자 안내만 이어진다."""
    demo = setup()
    at(hours=2, minutes=5)
    scheduler.tick()
    assert len(tools.pending_notifications()) == 1  # 같은 tick 에서 단계가 앞서가지 않는다
    demo.deliver_wait_outbox()
    step(demo)
    step(demo)
    assert cards(demo) == ["wait_unanswered", "wait_escalation_organizer"]
    assert minsu_status() == AttendanceStatus.PENDING


def test_ended_wait_task_never_escalates(store_env):
    demo = setup()
    at(hours=1)
    step(demo)
    task = tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks[0]
    tools.end_wait_task(EndWaitTaskIn(actor_id=seed.USER, room_id="G01", task_id=task.id,
                                      reason="explicit_wait_end"))
    at(hours=2)
    step(demo)
    assert cards(demo) == ["wait_unanswered"]
