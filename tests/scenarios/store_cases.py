"""Executable store scenarios. Chat/F09 display adapters are tested at this handoff."""
from __future__ import annotations

from datetime import date, timedelta

from contracts import clock, seed
from contracts.models import (ActionKind, AttendanceStatus, LocationKind,
                              ManagedLocation, Source, SourceKind, WaitTaskStatus)
from contracts.tool_specs import (ActionIn, CreateWaitTaskIn, EndWaitTaskIn,
                                  ListReservationsIn, ListWaitTasksIn,
                                  MoveLocationIn, RecordAttendanceIn, ReservationIdIn,
                                  SaveReservationIn, TripIdIn)
from mcp_server.calc.tools import calc_impact
from mcp_server.store import db, scheduler, tools


def _ids(actor=seed.USER, room=None):
    return {r.id for r in tools.list_reservations(ListReservationsIn(actor_id=actor, room_id=room)).reservations}


def _wait(rid="R02", at=None):
    return tools.create_wait_task(CreateWaitTaskIn(
        actor_id=seed.USER, room_id="G01", reservation_id=rid,
        target_user_id=seed.MINSU, check_at=at or seed.BASE_TIME + timedelta(hours=1)))


def case_T05(store_env):
    result = tools.persist_mock_event(seed.USER, seed.R06_AFTER_IMPORT)
    assert result.ok and result.reservation.source.simulated
    assert result.reservation.location.kind == LocationKind.UNASSIGNED
    assert "R06" in _ids() and "R06" not in _ids(seed.JISU, "G01")
    assert "R06" not in _ids(seed.USER, "G01") and "R06" not in _ids(seed.USER, "G02")


def case_T06(store_env):
    assert tools.persist_mock_event(seed.USER, seed.R06_AFTER_IMPORT).ok
    moved = tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R06", to_room_id="G01"))
    assert moved.ok and moved.reservation.trip_id == seed.TRIP_JEJU
    assert _ids(seed.JISU, "G01") == {"R02", "R03", "R06"}
    assert "R06" not in _ids(seed.USER, "G02")
    again = tools.persist_mock_event(seed.USER, seed.R06_AFTER_IMPORT)
    assert again.ok and again.deduplicated and again.reservation.location.room_id == "G01"
    assert len(_ids()) == 6 and not again.reservation.policy.registered
    changed = seed.R06_AFTER_IMPORT.model_copy(deep=True)
    changed.name = "다르게 들어온 예약"
    conflict = tools.persist_mock_event(seed.USER, changed)
    assert not conflict.ok and conflict.error_code.value == "conflict"


def case_T07(store_env):
    before = tools.get_reservation(ReservationIdIn(actor_id=seed.USER, reservation_id="R01")).reservation
    moved = tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01"))
    after = moved.reservation
    assert moved.ok and after.id == before.id and after.source == before.source and after.policy == before.policy
    assert after.location.room_id == "G01" and "R01" in _ids(seed.USER) and "R01" in _ids(seed.JISU, "G01")
    assert len(tools.reservation_history(seed.USER, "R01")) == 1


def case_T08(store_env):
    assert _ids() == {"R01", "R02", "R03", "R04", "R05"}
    assert _ids(seed.USER, "G01") == {"R02", "R03"}
    assert _ids(seed.USER, "G02") == {"R05"}
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01")).ok
    assert _ids() == {"R01", "R02", "R03", "R04", "R05"}
    assert _ids(seed.USER, "G01") == {"R01", "R02", "R03"}
    assert _ids(seed.USER, "G02") == {"R05"}


def case_T09(store_env):
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01")).ok
    for actor in (seed.JISU, seed.MINSU):
        result = tools.search_reservations(actor, "제주 숙소", "G01")
        assert [r.id for r in result.reservations] == ["R01"]
        assert tools.get_reservation(ReservationIdIn(actor_id=actor, room_id="G01", reservation_id="R01")).reservation.version == 2


def case_T10(store_env):
    duplicate = seed.R01.model_copy(deep=True)
    duplicate.id = "R07"
    duplicate.location = ManagedLocation(kind=LocationKind.ROOM, room_id="G01")
    duplicate.use_date = date(2026, 12, 25)
    duplicate.vendor = "다른 숙소 업체"
    duplicate.source = Source(kind=SourceKind.MANUAL, ref="test-R07", evidence="가상 예약")
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01")).ok
    assert tools.save_reservation(SaveReservationIn(actor_id=seed.USER, room_id="G01", reservation=duplicate)).ok
    matches = tools.search_reservations(seed.JISU, "제주 숙소", "G01").reservations
    assert len(matches) == 2 and {r.id for r in matches} == {"R01", "R07"}
    assert {r.id for r in tools.search_reservations(seed.JISU, "제주숙박", "G01").reservations} == {"R01", "R07"}
    assert {(r.use_date, r.vendor) for r in matches} == {(date(2026, 12, 20), None), (date(2026, 12, 25), "다른 숙소 업체")}
    assert tools.get_reservation(ReservationIdIn(actor_id=seed.JISU, room_id="G01", reservation_id="R07")).reservation.id == "R07"
    assert len(tools.reservation_history(seed.USER, "R01")) == 1


def case_T19(store_env):
    first = _wait()
    second = _wait()
    assert first.ok and second.deduplicated and first.tasks[0].id == second.tasks[0].id
    assert first.tasks[0].room_id == "G01" and first.tasks[0].target_user_id == seed.MINSU
    assert first.tasks[0].run_at.hour == 17
    assert len(tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks) == 1
    quick = _wait(at=seed.BASE_TIME + timedelta(minutes=1))
    assert quick.ok
    clock.set_now(seed.BASE_TIME + timedelta(minutes=1))
    scheduler.tick()
    assert any(t.id == quick.tasks[0].id and t.status == WaitTaskStatus.DONE
               for t in tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks)


def case_T20(store_env):
    task = _wait().tasks[0]
    clock.set_now(seed.BASE_TIME + timedelta(minutes=50))
    result = tools.record_attendance(RecordAttendanceIn(actor_id=seed.MINSU, room_id="G01",
        trip_id=seed.TRIP_JEJU, user_id=seed.MINSU, status=AttendanceStatus.YES))
    assert result.ok and next(a for a in result.attendances if a.user_id == seed.MINSU).status == AttendanceStatus.YES
    assert calc_impact(ReservationIdIn(actor_id=seed.USER, room_id="G01", reservation_id="R02")).headcount_yes == 3
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    scheduler.tick()
    listed = tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks
    assert next(t for t in listed if t.id == task.id).end_reason == "reply_received"
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM notification_outbox").fetchone()[0] == 0


def case_T21(store_env):
    _wait()
    clock.set_now(seed.BASE_TIME + timedelta(hours=1))
    scheduler.tick()
    scheduler.tick()
    with db.connect() as conn:
        rows = conn.execute("SELECT payload FROM notification_outbox WHERE state='pending'").fetchall()
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == 0
    assert len(rows) == 1
    import json
    content = json.loads(rows[0][0])
    assert content["status"] == "awaiting_reply"
    assert content["recommended_at"].startswith("2026-12-10T17:30")
    assert content["deadline_at"].startswith("2026-12-10T18:00")
    db.reset_to_seed()
    _wait()
    clock.set_now(seed.BASE_TIME + timedelta(hours=2, minutes=5))
    scheduler.tick()
    with db.connect() as conn:
        rows = conn.execute("SELECT payload FROM notification_outbox WHERE state='pending'").fetchall()
    assert len(rows) == 1
    assert json.loads(rows[0][0])["status"] == "free_cancellation_ended"
    assert next(a for a in tools.get_attendance(TripIdIn(actor_id=seed.USER, room_id="G01", trip_id=seed.TRIP_JEJU)).attendances if a.user_id == seed.MINSU).status == AttendanceStatus.PENDING


def case_T22(store_env):
    task = _wait().tasks[0]
    other = _wait("R03").tasks[0]
    result = tools.end_wait_task(EndWaitTaskIn(actor_id=seed.USER, room_id="G01", task_id=task.id,
                                              reason="explicit_wait_end"))
    assert result.ok and result.tasks[0].end_reason == "explicit_wait_end"
    assert next(t for t in tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks if t.id == other.id).status == WaitTaskStatus.PENDING
    evidence = Source(kind=SourceKind.PDF, ref="test-confirmation", evidence="가상 취소 확인서")
    action = tools.record_reservation_action(ActionIn(actor_id=seed.USER, room_id="G01", reservation_id="R03",
        kind=ActionKind.CONFIRMATION_EVIDENCE, evidence=evidence))
    assert action.ok
    assert next(t for t in tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks
                if t.id == other.id).status == WaitTaskStatus.PENDING
    # The trusted verifier handoff is a test double; merely recording a PDF claim is insufficient.
    assert tools.end_tasks_after_verified_cancellation(action.action.id)
    listed = tools.list_wait_tasks(ListWaitTasksIn(actor_id=seed.USER, room_id="G01")).tasks
    assert next(t for t in listed if t.id == other.id).end_reason == "confirmed_reservation_cancellation"


def case_T26(store_env):
    denied = tools.get_reservation(ReservationIdIn(actor_id=seed.JISU, reservation_id="R04"))
    assert not denied.ok and denied.reservation is None and denied.record.sources == []
    assert not tools.move_reservation(MoveLocationIn(actor_id=seed.JISU, reservation_id="R04", to_room_id="G01")).ok
    denied = tools.get_reservation(ReservationIdIn(actor_id=seed.JISU, room_id="G01", reservation_id="R05"))
    assert not denied.ok and denied.reservation is None and denied.record.sources == []
    assert not tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G03")).ok
    assert not tools.list_reservations(ListReservationsIn(actor_id=seed.USER, room_id="G03")).ok


def case_T27(store_env):
    with db.connect() as conn:
        conn.execute("CREATE TRIGGER fail_move BEFORE UPDATE ON reservations BEGIN SELECT RAISE(ABORT, 'test failure'); END")
    failed = tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01"))
    assert not failed.ok and failed.reservation is None and failed.error_code.value == "tool_failure"
    assert tools.get_reservation(ReservationIdIn(actor_id=seed.USER, reservation_id="R01")).reservation.location.kind == LocationKind.PERSONAL
    assert not tools.reservation_history(seed.USER, "R01")
    with db.connect() as conn:
        conn.execute("DROP TRIGGER fail_move")
    assert tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01")).ok
    db.init_db(str(db._path))  # new connection; persisted state must survive
    again = tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id="R01", to_room_id="G01"))
    assert again.deduplicated and len(_ids()) == 5
    item = tools.get_reservation(ReservationIdIn(actor_id=seed.USER, reservation_id="R01")).reservation
    assert item.policy == seed.R01.policy and item.source == seed.R01.source
    assert len(tools.reservation_history(seed.USER, "R01")) == 1
