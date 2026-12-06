"""store 검토 수정 사항: 대리 답변 시각, 대기 작업 실패·재시도, 공유 시각, 계산 엔진과 같은 알림 기한."""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from contracts import clock, seed
from contracts.clock import KST
from contracts.models import AttendanceStatus, WaitTaskStatus
from contracts.tool_specs import (CreateWaitTaskIn, LastWaitIn, ListWaitTasksIn,
                                  RecordAttendanceIn, RunDueIn, WaitTaskIdIn)
from mcp_server.calc.data import get_data_source
from mcp_server.calc.tools import calc_last_wait
from mcp_server.store import db, scheduler, tools


def _kst(month, day, hour, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=KST)


def _minsu(actor, status=AttendanceStatus.PENDING, at=None):
    return tools.record_attendance(RecordAttendanceIn(actor_id=actor, room_id="G01", trip_id=seed.TRIP_JEJU,
                                                      user_id=seed.MINSU, status=status, expected_reply_at=at))


def _wait(rid="R02", at=None):
    return tools.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01", reservation_id=rid,
        target_user_id=seed.MINSU, check_at=at or seed.BASE_TIME + timedelta(hours=1))).tasks[0]


def _task(task_id):
    return next(t for t in tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks
                if t.id == task_id)


def test_member_relays_reply_time_and_calc_sees_it(store_env):
    """T12·T18: 총무가 "민수 답이 내일 11시로 늦어졌어"라고 전한다."""
    result = _minsu(seed.USER, at=_kst(12, 11, 11))
    assert result.ok and result.record.after["recorded_by"] == seed.USER and result.record.after["relayed"]
    minsu = next(a for a in result.attendances if a.user_id == seed.MINSU)
    assert minsu.status == AttendanceStatus.PENDING and minsu.expected_reply_at == _kst(12, 11, 11)
    decisions = {d.kind: d for d in calc_last_wait(LastWaitIn(actor_id=seed.USER, room_id="G01",
                                                              reservation_id="R02")).decisions}
    assert decisions["keep"].status == "reply_time_adjust"
    assert decisions["cancel"].last_wait_at == _kst(12, 10, 17, 30)


def test_relay_cannot_answer_for_someone_else(store_env):
    assert not _minsu(seed.USER, AttendanceStatus.YES).ok
    assert not _minsu(seed.USER, AttendanceStatus.NO).ok
    assert _minsu(seed.USER).error_code.value == "invalid_input"  # 바꿀 시각 없이 대리 기록 불가
    outsider = tools.record_attendance(RecordAttendanceIn(actor_id=seed.USER, room_id="G01",
        trip_id=seed.TRIP_JEJU, user_id=seed.MOM, status=AttendanceStatus.PENDING, expected_reply_at=_kst(12, 11, 9)))
    assert not outsider.ok  # 제주 여행에 접근할 수 없는 사람
    assert _minsu(seed.MINSU, AttendanceStatus.YES).ok
    assert _minsu(seed.USER, at=_kst(12, 11, 11)).error_code.value == "conflict"  # 확정 답을 되돌리지 않는다


def test_pending_without_time_keeps_known_reply_time(store_env):
    result = _minsu(seed.MINSU)
    assert next(a for a in result.attendances if a.user_id == seed.MINSU).expected_reply_at == _kst(12, 10, 16, 30)


def test_failed_task_is_recorded_and_retry_runs_it(store_env, monkeypatch):
    broken, healthy = _wait("R02"), _wait("R03")
    original = tools._deadline_content

    def flaky(reservation, now):
        if reservation.id == "R02":
            raise RuntimeError("test failure")
        return original(reservation, now)

    monkeypatch.setattr(tools, "_deadline_content", flaky)
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    result = tools.run_due_wait_tasks(RunDueIn(actor_id=seed.USER, room_id="G01"))
    assert not result.ok and result.error_code.value == "tool_failure" and not result.record.ok
    assert _task(broken.id).status == WaitTaskStatus.FAILED and "test failure" in _task(broken.id).payload["error"]
    assert _task(healthy.id).status == WaitTaskStatus.DONE  # 다른 작업은 계속 처리
    assert [q["reservation_id"] for q in tools.pending_notifications()] == ["R03"]

    monkeypatch.setattr(tools, "_deadline_content", original)
    retried = tools.retry_wait_task(WaitTaskIdIn(actor_id=seed.USER, room_id="G01", task_id=broken.id))
    assert retried.ok and retried.tasks[0].id == broken.id
    assert _task(broken.id).status == WaitTaskStatus.DONE
    assert sorted(q["reservation_id"] for q in tools.pending_notifications()) == ["R02", "R03"]


def test_scheduler_tick_survives_failure(store_env, monkeypatch):
    _wait("R02")
    monkeypatch.setattr(tools, "_deadline_content", lambda *_: (_ for _ in ()).throw(RuntimeError("x")))
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    scheduler.tick()  # 예외를 밖으로 던지지 않고 FAILED 로 남긴다
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notification_outbox").fetchone()[0] == 0


def test_separate_scheduler_follows_web_test_clock(store_env):
    from mcp_server.chat.service import DemoState

    assert db.load_clock_override() == seed.BASE_TIME  # 테스트 초기화 = 기준 시각
    DemoState(store_mode="team").set_clock(_kst(12, 10, 17))
    assert db.load_clock_override() == _kst(12, 10, 17)
    clock.reset()
    scheduler.sync_clock()  # 별도 프로세스가 하는 일
    assert clock.now() == _kst(12, 10, 17)
    db.save_clock_override(None)
    scheduler.sync_clock()
    assert db.load_clock_override() is None
    assert clock.now() != _kst(12, 10, 17)  # 고정 시각이 풀리고 실제 시각으로 돌아감


def test_reminder_uses_user_buffer_and_current_fee(store_env):
    get_data_source().buffer_minutes = 15  # T15: 여유 시간 15분
    _wait("R02")
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    scheduler.tick()
    content = json.loads(tools.pending_notifications()[0]["payload"])
    assert content["recommended_at"].startswith("2026-12-10T17:45")
    assert content["deadline_at"].startswith("2026-12-10T18:00") and content["buffer_minutes"] == 15

    clock.set_now(_kst(12, 10, 18, 5))
    ready = tools.prepare_notification_delivery(tools.pending_notifications()[0]["dedupe_key"])
    assert ready["content"]["status"] == "free_cancellation_ended"
    assert ready["content"]["current_fee_krw"] == 20_000
    assert ready["content"]["current_deadline_at"].startswith("2026-12-11T18:00")


def test_delayed_reminder_text_mentions_paid_fee(store_env):
    from mcp_server.chat.service import DemoState

    demo = DemoState(store_mode="team")
    _wait("R02")
    clock.set_now(_kst(12, 10, 18, 5))
    scheduler.tick()
    demo.deliver_wait_outbox()
    text = demo.state(seed.USER, "G01")["messages"][0]["content"]["text"]
    assert "무료 취소 마감" in text and "20,000원" in text
