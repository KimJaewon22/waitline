"""Reservation, access control and wait-task MCP handlers."""
from __future__ import annotations

import sqlite3
import json
import uuid
from datetime import timedelta
from difflib import SequenceMatcher

from contracts import clock, dedupe, seed
from contracts.execution_log import ExecutionRecord
from contracts.execution_log import BasisStep
from contracts.models import (ActionKind, Attendance, AttendanceStatus, LocationKind,
                              ManagedLocation, Notification, Reservation, Room,
                              WaitTask, WaitTaskStatus)
from contracts.tool_specs import (
    ActionIn, ActionOut, AttendanceOut, BufferOut, CheckDuplicateIn, CheckDuplicateOut,
    ConditionOut, CorrectReservationIn, CreateWaitTaskIn, DuplicateStatus,
    EndWaitTaskIn, ErrorCode, ListReservationsIn, ListReservationsOut,
    ListWaitTasksIn, MoveLocationIn, RecordAttendanceIn, ReservationIdIn,
    ReservationOut, RunDueIn, SaveReservationIn, SetBufferIn, SetConditionIn, TripIdIn,
    WaitTaskIdIn, WaitTaskOut,
)

from . import db, drafts


def _record(tool, actor, ok, before=None, after=None, error=None, sources=None):
    return ExecutionRecord(tool=tool, actor_id=actor, input_summary=tool, ok=ok,
                           before=before, after=after, error=error, sources=sources or [])


def _error(cls, tool, actor, code=ErrorCode.PERMISSION_DENIED):
    # Permission failures reveal neither the existence nor the source of a reservation.
    return cls(ok=False, error_code=code, error=code.value,
               record=_record(tool, actor, False, error=code.value))


def _reservation(conn, rid):
    row = conn.execute("SELECT payload FROM reservations WHERE id=?", (rid,)).fetchone()
    return Reservation.model_validate_json(row[0]) if row else None


def _room(conn, room_id):
    row = conn.execute("SELECT payload FROM rooms WHERE id=?", (room_id,)).fetchone()
    return Room.model_validate_json(row[0]) if row else None


def _member(conn, actor, room_id):
    room = _room(conn, room_id)
    return bool(room and actor in room.member_ids)


def _view(conn, actor, context_room, reservation):
    if context_room is not None:
        return (_member(conn, actor, context_room) and
                reservation.location.kind == LocationKind.ROOM and
                reservation.location.room_id == context_room)
    if reservation.location.kind == LocationKind.ROOM:
        return _member(conn, actor, reservation.location.room_id)
    return reservation.owner_id == actor


def _edit(conn, actor, context_room, reservation):
    # Moving a shared booking requires the registered owner, even though room
    # members may read it. A room context cannot reach a different location.
    if reservation.owner_id != actor:
        return False
    if context_room is not None:
        return (_member(conn, actor, context_room) and
                reservation.location.kind == LocationKind.ROOM and
                reservation.location.room_id == context_room)
    return _view(conn, actor, None, reservation)


def _history(conn, before, after, action, actor):
    conn.execute("INSERT INTO reservation_history (reservation_id,action,actor_id,at,before_payload,after_payload) VALUES (?,?,?,?,?,?)",
                 (after.id, action, actor, clock.now().isoformat(),
                  before.model_dump_json() if before else None, after.model_dump_json()))


def reservation_history(actor_id: str, reservation_id: str, room_id: str | None = None):
    """Read-only history adapter for the future web preview; access checked first."""
    with db.connect() as conn:
        reservation = _reservation(conn, reservation_id)
        if not reservation or not _view(conn, actor_id, room_id, reservation):
            return []
        return [dict(row) for row in conn.execute(
            "SELECT action,actor_id,at,before_payload,after_payload FROM reservation_history WHERE reservation_id=? ORDER BY id",
            (reservation_id,))]


def check_duplicate(args: CheckDuplicateIn) -> CheckDuplicateOut:
    incoming = args.reservation
    key = incoming.dedupe_key or dedupe.reservation_key(incoming.external_ref, incoming.source.ref)
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM reservations WHERE dedupe_key=? OR id=?", (key, incoming.id)).fetchone()
        if not row:
            return CheckDuplicateOut(record=_record("check_duplicate", args.actor_id, True))
        current = Reservation.model_validate_json(row[0])
        if not _view(conn, args.actor_id, args.room_id, current):
            return _error(CheckDuplicateOut, "check_duplicate", args.actor_id)
        fields = [name for name in ("name", "use_date", "use_end_date", "amount_krw", "policy")
                  if getattr(current, name) != getattr(incoming, name)]
        status = DuplicateStatus.CONFLICT if fields else DuplicateStatus.DUPLICATE
        return CheckDuplicateOut(status=status, existing_reservation_id=current.id,
                                 conflicting_fields=fields,
                                 record=_record("check_duplicate", args.actor_id, True))


_FIELD_LABELS = {"name": "예약명", "use_date": "이용일", "use_end_date": "종료일", "amount_krw": "금액", "policy": "취소 규정"}


def _strip_evidence(value):
    """규정 비교에서 근거 문구(source·note)는 뺀다. 같은 답을 다르게 적었다고 다른 예약이 되지는 않는다."""
    if isinstance(value, dict):
        return {k: _strip_evidence(v) for k, v in value.items() if k not in ("source", "note")}
    if isinstance(value, list):
        return [_strip_evidence(v) for v in value]
    return value


def _content_diff(old: Reservation, incoming: Reservation) -> list[str]:
    """같은 확인서(dedupe_key)인데 내용이 실제로 다른 항목. 위치·버전·근거 문구는 내용이 아니다."""
    out = []
    for name in _FIELD_LABELS:
        a, b = getattr(old, name), getattr(incoming, name)
        if name == "policy":
            a, b = _strip_evidence(a.model_dump(mode="json")), _strip_evidence(b.model_dump(mode="json"))
        if a != b:
            out.append(name)
    return out


def save_reservation(args: SaveReservationIn) -> ReservationOut:
    if args.reservation is None:
        return _save_from_draft(args)
    item = args.reservation.model_copy(deep=True)
    if item.owner_id != args.actor_id:
        return _error(ReservationOut, "save_reservation", args.actor_id)
    if item.source.kind.value == "event" and item.location.kind != LocationKind.UNASSIGNED:
        return _error(ReservationOut, "save_reservation", args.actor_id, ErrorCode.INVALID_INPUT)
    if item.location.kind == LocationKind.ROOM:
        if args.room_id != item.location.room_id:
            return _error(ReservationOut, "save_reservation", args.actor_id)
    elif args.room_id is not None:
        return _error(ReservationOut, "save_reservation", args.actor_id)
    key = item.dedupe_key or dedupe.reservation_key(item.external_ref, item.source.ref)
    item.dedupe_key = key
    try:
        with db.connect() as conn:
            if item.location.kind == LocationKind.ROOM and not _member(conn, args.actor_id, item.location.room_id):
                return _error(ReservationOut, "save_reservation", args.actor_id)
            row = conn.execute("SELECT payload FROM reservations WHERE id=? OR dedupe_key=?",
                               (item.id, key)).fetchone()
            if row:
                old = Reservation.model_validate_json(row[0])
                if not _view(conn, args.actor_id, args.room_id, old):
                    return _error(ReservationOut, "save_reservation", args.actor_id)
                same = old.id == item.id and old.model_dump(exclude={"dedupe_key"}) == item.model_dump(exclude={"dedupe_key"})
                if not same and (old.dedupe_key != key or _content_diff(old, item)):
                    # 같은 id 인데 다른 확인서이거나, 같은 확인서인데 내용이 다르다: 덮어쓰지 않고 충돌로 알린다.
                    return _error(ReservationOut, "save_reservation", args.actor_id, ErrorCode.CONFLICT)
                # 같은 확인서를 다시 저장: 오류가 아니라 기존 예약을 돌려준다(덮어쓰지 않음).
                # 옮겨졌거나 보완·수정돼 위치·버전·근거가 달라졌더라도 내용이 같으면 같은 예약이다.
                return ReservationOut(reservation=old, deduplicated=True,
                                      message="이미 등록된 예약이에요. 새로 만들지 않고 기존 예약을 그대로 보여드려요.",
                                      record=_record("save_reservation", args.actor_id, True))
            if args.expected_version not in (None, 0):
                return _error(ReservationOut, "save_reservation", args.actor_id, ErrorCode.CONFLICT)
            conn.execute("INSERT INTO reservations (id,payload,dedupe_key,event_id) VALUES (?,?,?,?)",
                         (item.id, item.model_dump_json(), key,
                          item.source.ref if item.source.kind.value == "event" else None))
            _history(conn, None, item, "created", args.actor_id)
        return ReservationOut(reservation=item, record=_record("save_reservation", args.actor_id, True,
                                                               after={"id": item.id}, sources=[item.source]))
    except sqlite3.Error:
        return _error(ReservationOut, "save_reservation", args.actor_id, ErrorCode.TOOL_FAILURE)


def _save_from_draft(args: SaveReservationIn) -> ReservationOut:
    """보관된 초안으로 최초 저장. ready_to_save 가 아니면 MISSING_INFO. 저장되면 초안은 삭제한다."""
    tool = "save_reservation"
    try:
        with db.connect() as conn:
            d = drafts.load(conn, args.draft_id, args.actor_id)
            if d is None:
                # 이미 저장한 내 초안이면 오류 없이 그 예약을 돌려준다. 볼 수 없으면 존재를 드러내지 않는다 (T26)
                rid = drafts.saved_reservation_id(conn, args.draft_id, args.actor_id)
                saved = _reservation(conn, rid) if rid else None
                if saved is not None and _view(conn, args.actor_id, args.room_id, saved):
                    return ReservationOut(reservation=saved, deduplicated=True,
                                          message="이미 등록된 예약이에요. 이 초안은 이미 저장돼 있어서 기존 예약을 그대로 보여드려요.",
                                          record=_record(tool, args.actor_id, True))
        if d is None:  # 없는 초안과 남의 초안은 구분하지 않는다 (T26)
            return _error(ReservationOut, tool, args.actor_id)
        if not d.ready:
            pending = d.missing + [f"{n}(확인 필요)" for n in d.needs]
            msg = "아직 저장할 수 없습니다. 확인할 항목: " + ", ".join(pending)
            return ReservationOut(ok=False, error=msg, error_code=ErrorCode.MISSING_INFO,
                                  record=_record(tool, args.actor_id, False, error=msg,
                                                 after={"draft_id": d.draft_id, "missing_fields": d.missing,
                                                        "needs_confirmation": d.needs}))
        result = save_reservation(SaveReservationIn(actor_id=args.actor_id, room_id=args.room_id,
                                                    reservation=d.reservation, expected_version=args.expected_version))
        if result.ok:
            with db.connect() as conn:
                drafts.delete(conn, d.draft_id)
                if result.reservation is not None:
                    drafts.mark_saved(conn, d.draft_id, args.actor_id, result.reservation.id)
        return result
    except sqlite3.Error:
        return _error(ReservationOut, tool, args.actor_id, ErrorCode.TOOL_FAILURE)


def persist_mock_event(actor_id: str, draft: Reservation) -> ReservationOut:
    """F09 handoff: persist an already parsed event as private/unassigned."""
    if (draft.owner_id != actor_id or draft.location.kind != LocationKind.UNASSIGNED
            or draft.source.kind.value != "event" or not draft.source.simulated):
        return _error(ReservationOut, "persist_mock_event", actor_id, ErrorCode.INVALID_INPUT)
    result = save_reservation(SaveReservationIn(actor_id=actor_id, reservation=draft))
    if not result.ok and result.error_code == ErrorCode.CONFLICT:
        with db.connect() as conn:
            row = conn.execute("SELECT payload FROM reservations WHERE event_id=?", (draft.source.ref,)).fetchone()
            if row:
                existing = Reservation.model_validate_json(row[0])
                comparable = {"location", "trip_id", "version", "dedupe_key"}
                if (existing.owner_id == actor_id
                        and existing.model_dump(exclude=comparable) == draft.model_dump(exclude=comparable)):
                    return ReservationOut(reservation=existing, deduplicated=True,
                                          record=_record("persist_mock_event", actor_id, True))
    return result


def correct_reservation(args: CorrectReservationIn) -> ReservationOut:
    allowed = {"name", "vendor", "use_date", "use_end_date", "use_time", "use_end_time", "party_size",
               "amount_krw", "min_participants", "arrival_deadline", "policy", "external_ref"}
    if not args.changes or set(args.changes) - allowed:
        return _error(ReservationOut, "correct_reservation", args.actor_id, ErrorCode.INVALID_INPUT)
    try:
        with db.connect() as conn:
            old = _reservation(conn, args.reservation_id)
            if not old or not _edit(conn, args.actor_id, args.room_id, old):
                return _error(ReservationOut, "correct_reservation", args.actor_id)
            if args.expected_version is not None and old.version != args.expected_version:
                return _error(ReservationOut, "correct_reservation", args.actor_id, ErrorCode.CONFLICT)
            item = old.model_copy(update={**args.changes, "source": args.source, "version": old.version + 1})
            item = Reservation.model_validate(item.model_dump())
            conn.execute("UPDATE reservations SET payload=? WHERE id=?", (item.model_dump_json(), item.id))
            _history(conn, old, item, "corrected", args.actor_id)
        return ReservationOut(reservation=item, record=_record("correct_reservation", args.actor_id, True,
                                                               sources=[args.source]))
    except (sqlite3.Error, ValueError):
        return _error(ReservationOut, "correct_reservation", args.actor_id, ErrorCode.TOOL_FAILURE)


def get_reservation(args: ReservationIdIn) -> ReservationOut:
    with db.connect() as conn:
        item = _reservation(conn, args.reservation_id)
        if not item or not _view(conn, args.actor_id, args.room_id, item):
            return _error(ReservationOut, "get_reservation", args.actor_id)
        return ReservationOut(reservation=item, record=_record("get_reservation", args.actor_id, True,
                                                               sources=[item.source]))


def list_reservations(args: ListReservationsIn) -> ListReservationsOut:
    with db.connect() as conn:
        if args.room_id is not None and not _member(conn, args.actor_id, args.room_id):
            return _error(ListReservationsOut, "list_reservations", args.actor_id)
        items = [Reservation.model_validate_json(row[0]) for row in conn.execute("SELECT payload FROM reservations")]
        visible = [r for r in items if _view(conn, args.actor_id, args.room_id, r)
                   and (args.trip_id is None or r.trip_id == args.trip_id)]
        if args.trip_id is not None and not visible:
            # T26: 볼 수 있는 예약이 없는 여행은 있는지 없는지 구분하지 않고 같은 거절로 답한다.
            return _error(ListReservationsOut, "list_reservations", args.actor_id)
        return ListReservationsOut(reservations=visible, record=_record("list_reservations", args.actor_id, True))


def search_reservations(actor_id: str, query: str, room_id: str | None = None) -> ListReservationsOut:
    """Web/MCP adapter: all matching candidates carry date and vendor for selection."""
    result = list_reservations(ListReservationsIn(actor_id=actor_id, room_id=room_id))
    if result.ok:
        result.reservations = [r for r in result.reservations if matches_reservation_name(query, r.name)]
    return result


def matches_reservation_name(query: str, name: str) -> bool:
    q = "".join(c for c in query.casefold() if c.isalnum())
    n = "".join(c for c in name.casefold() if c.isalnum())
    return bool(q and n and (q in n or n in q or SequenceMatcher(None, q, n).ratio() >= 0.72))


def move_reservation(args: MoveLocationIn) -> ReservationOut:
    try:
        with db.connect() as conn:
            old = _reservation(conn, args.reservation_id)
            if not old or not _edit(conn, args.actor_id, args.room_id, old):
                return _error(ReservationOut, "move_reservation", args.actor_id)
            if args.to_room_id is not None and not _member(conn, args.actor_id, args.to_room_id):
                return _error(ReservationOut, "move_reservation", args.actor_id)
            target = ManagedLocation(kind=LocationKind.ROOM, room_id=args.to_room_id) if args.to_room_id else ManagedLocation(kind=LocationKind.PERSONAL)
            if old.location == target:
                return ReservationOut(reservation=old, deduplicated=True,
                                      message="이미 그 위치에 있는 예약이에요. 그대로 두었어요.",
                                      record=_record("move_reservation", args.actor_id, True))
            trip_id = old.trip_id
            if old.location.kind == LocationKind.PERSONAL and args.to_room_id and trip_id is None:
                # 개인 예약을 방으로 옮길 때 여행이 비어 있으면 방의 여행에 연결한다. 여행이 여럿이면 추측하지 않고 묻는다.
                room_trips = sorted({r.trip_id for r in (Reservation.model_validate_json(x[0]) for x in
                                                         conn.execute("SELECT payload FROM reservations").fetchall())
                                     if r.location.room_id == args.to_room_id and r.trip_id})
                if args.trip_id is not None:
                    if args.trip_id not in room_trips:
                        return _error(ReservationOut, "move_reservation", args.actor_id, ErrorCode.INVALID_INPUT)
                    room_trips = [args.trip_id]
                if len(room_trips) > 1:
                    msg = "이 방에는 여행이 여러 개입니다. 어느 여행(" + ", ".join(room_trips) + ")에 넣을지 알려 주세요."
                    return ReservationOut(ok=False, error=msg, error_code=ErrorCode.MISSING_INFO,
                                          record=_record("move_reservation", args.actor_id, False, error=msg))
                trip_id = room_trips[0] if room_trips else None
            elif old.location.kind == LocationKind.UNASSIGNED and args.to_room_id:
                row = conn.execute("SELECT payload FROM reservations").fetchall()
                room_trips = [r.trip_id for r in (Reservation.model_validate_json(x[0]) for x in row)
                              if r.location.room_id == args.to_room_id and r.trip_id]
                trip_id = room_trips[0] if room_trips and len(set(room_trips)) == 1 else None
            item = old.model_copy(update={"location": target, "trip_id": trip_id,
                                          "version": old.version + 1})
            conn.execute("UPDATE reservations SET payload=? WHERE id=?", (item.model_dump_json(), item.id))
            _history(conn, old, item, "moved", args.actor_id)
            for task in _tasks(conn):
                if task.reservation_id != item.id:
                    continue
                if task.status != WaitTaskStatus.PENDING:
                    if _pending_outbox(conn, task.id):
                        _end_task(conn, task, "reservation_location_changed")
                    continue
                if target.kind != LocationKind.ROOM:
                    _end_task(conn, task, "reservation_moved_to_personal")
                elif task.target_user_id and not _member(conn, task.target_user_id, target.room_id):
                    _end_task(conn, task, "target_not_in_new_room")
                else:
                    task.room_id = target.room_id
                    conn.execute("UPDATE wait_tasks SET payload=? WHERE id=?", (task.model_dump_json(), task.id))
        return ReservationOut(reservation=item, record=_record("move_reservation", args.actor_id, True,
                                                               before={"location": old.location.model_dump()},
                                                               after={"location": target.model_dump()}, sources=[old.source]))
    except sqlite3.Error:
        return _error(ReservationOut, "move_reservation", args.actor_id, ErrorCode.TOOL_FAILURE)


def record_reservation_action(args: ActionIn) -> ActionOut:
    # A statement or report is never proof of vendor cancellation. A verified
    # confirmation is stored separately; the vendor API is not invoked here.
    from contracts.models import ActionRecord
    with db.connect() as conn:
        item = _reservation(conn, args.reservation_id)
        if not item or not _edit(conn, args.actor_id, args.room_id, item):
            return _error(ActionOut, "record_reservation_action", args.actor_id)
        key = args.dedupe_key or dedupe.make_key("action", args.reservation_id, args.kind,
                                                 args.evidence.ref if args.evidence else args.note)
        row = conn.execute("SELECT payload FROM action_records WHERE dedupe_key=?", (key,)).fetchone()
        if row:
            return ActionOut(action=ActionRecord.model_validate_json(row[0]), deduplicated=True)
        action = ActionRecord(id=str(uuid.uuid4()), reservation_id=item.id, kind=args.kind,
                              actor_id=args.actor_id, recorded_at=clock.now(), evidence=args.evidence,
                              note=args.note, dedupe_key=key)
        conn.execute("INSERT INTO action_records VALUES (?,?,?)", (action.id, action.model_dump_json(), key))
        return ActionOut(action=action, record=_record("record_reservation_action", args.actor_id, True))


def end_tasks_after_verified_cancellation(action_id: str) -> bool:
    """Trusted document-verification handoff; never exposed as an MCP tool.

    Recording a purported confirmation alone cannot end a task. The caller
    must verify the document before invoking this backend-only function.
    """
    from contracts.models import ActionRecord
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM action_records WHERE id=?", (action_id,)).fetchone()
        if not row:
            return False
        action = ActionRecord.model_validate_json(row[0])
        evidence = action.evidence
        if (action.kind != ActionKind.CONFIRMATION_EVIDENCE or evidence is None
                or evidence.kind.value not in ("image", "pdf") or evidence.simulated):
            return False
        _end_reservation_tasks(conn, action.reservation_id, "confirmed_reservation_cancellation")
        return True


def _trip_allowed(conn, actor, context_room, trip_id):
    return any(r.trip_id == trip_id and _view(conn, actor, context_room, r)
               for r in (Reservation.model_validate_json(row[0]) for row in conn.execute("SELECT payload FROM reservations")))


def record_attendance(args: RecordAttendanceIn) -> AttendanceOut:
    """Only the user confirms yes/no. A trip member may relay a new reply time (T12, T18)."""
    proxy = args.actor_id != args.user_id
    with db.connect() as conn:
        if (not _trip_allowed(conn, args.actor_id, args.room_id, args.trip_id)
                or (proxy and not _trip_allowed(conn, args.user_id, args.room_id, args.trip_id))):
            return _error(AttendanceOut, "record_attendance", args.actor_id)
        row = conn.execute("SELECT payload FROM attendances WHERE trip_id=? AND user_id=?", (args.trip_id, args.user_id)).fetchone()
        old = Attendance.model_validate_json(row[0]) if row else None
        if proxy:
            # A relayed message cannot confirm, decline or reopen someone else's answer.
            if args.status != AttendanceStatus.PENDING:
                return _error(AttendanceOut, "record_attendance", args.actor_id)
            if args.expected_reply_at is None:
                return _error(AttendanceOut, "record_attendance", args.actor_id, ErrorCode.INVALID_INPUT)
            if old and old.status != AttendanceStatus.PENDING:
                return _error(AttendanceOut, "record_attendance", args.actor_id, ErrorCode.CONFLICT)
        expected = args.expected_reply_at
        if expected is None and args.status == AttendanceStatus.PENDING and old:
            expected = old.expected_reply_at  # keep the known reply time
        item = Attendance(trip_id=args.trip_id, room_id=args.room_id or (old.room_id if old else None),
                          user_id=args.user_id, status=args.status,
                          expected_reply_at=expected,
                          responded_at=clock.now() if args.status != AttendanceStatus.PENDING else None)
        conn.execute("INSERT INTO attendances VALUES (?,?,?) ON CONFLICT(trip_id,user_id) DO UPDATE SET payload=excluded.payload",
                     (item.trip_id, item.user_id, item.model_dump_json()))
        if item.status != AttendanceStatus.PENDING:
            for task in _tasks(conn):
                reservation = _reservation(conn, task.reservation_id)
                if ((task.status == WaitTaskStatus.PENDING or _pending_outbox(conn, task.id))
                        and task.target_user_id == item.user_id
                        and reservation and reservation.trip_id == item.trip_id):
                    _end_task(conn, task, "reply_received")
        rows = [Attendance.model_validate_json(r[0]) for r in conn.execute("SELECT payload FROM attendances WHERE trip_id=?", (args.trip_id,))]
        before = old.model_dump(mode="json") if old else None
        after = {**item.model_dump(mode="json"), "recorded_by": args.actor_id,
                 "relayed": proxy}
        return AttendanceOut(attendances=rows, record=_record("record_attendance", args.actor_id, True,
                                                              before=before, after=after))


def get_attendance(args: TripIdIn) -> AttendanceOut:
    with db.connect() as conn:
        if not _trip_allowed(conn, args.actor_id, args.room_id, args.trip_id):
            return _error(AttendanceOut, "get_attendance", args.actor_id)
        rows = [Attendance.model_validate_json(r[0]) for r in conn.execute("SELECT payload FROM attendances WHERE trip_id=?", (args.trip_id,))]
        return AttendanceOut(attendances=rows, record=_record("get_attendance", args.actor_id, True))


def _trip_conditions(conn, trip_id):
    from contracts.models import Condition
    return [c for c in (Condition.model_validate_json(r[0]) for r in conn.execute("SELECT payload FROM conditions"))
            if c.trip_id == trip_id]


def set_condition(args: SetConditionIn) -> ConditionOut:
    """Trip-level conditions. A min headcount replaces the previous trip value (T13: 2 -> 3 -> 2);
    a required person is stored once per user. The vendor minimum lives on the reservation and is untouched."""
    from contracts.models import Condition, ConditionKind
    params = dict(args.params)
    if args.kind == ConditionKind.MIN_HEADCOUNT:
        n = params.get("min_headcount")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            return _error(ConditionOut, "set_condition", args.actor_id, ErrorCode.INVALID_INPUT)
    elif args.kind == ConditionKind.REQUIRED_PERSON and not params.get("user_id"):
        return _error(ConditionOut, "set_condition", args.actor_id, ErrorCode.INVALID_INPUT)
    with db.connect() as conn:
        if not _trip_allowed(conn, args.actor_id, args.room_id, args.trip_id):
            return _error(ConditionOut, "set_condition", args.actor_id)
        same = []
        if args.kind == ConditionKind.MIN_HEADCOUNT:
            same = [c for c in _trip_conditions(conn, args.trip_id) if c.kind == args.kind]
        elif args.kind == ConditionKind.REQUIRED_PERSON:
            same = [c for c in _trip_conditions(conn, args.trip_id)
                    if c.kind == args.kind and c.params.get("user_id") == params["user_id"]]
        before = [c.model_dump(mode="json") for c in same]
        if same:  # keep the first row, update it in place, drop stale duplicates
            item = same[0].model_copy(update={"params": params, "created_by": args.actor_id,
                                              "room_id": args.room_id or same[0].room_id})
            conn.execute("UPDATE conditions SET payload=? WHERE id=?", (item.model_dump_json(), item.id))
            for stale in same[1:]:
                conn.execute("DELETE FROM conditions WHERE id=?", (stale.id,))
        else:
            item = Condition(id=str(uuid.uuid4()), trip_id=args.trip_id, room_id=args.room_id,
                             kind=args.kind, params=params, created_by=args.actor_id)
            conn.execute("INSERT INTO conditions VALUES (?,?)", (item.id, item.model_dump_json()))
        rows = _trip_conditions(conn, args.trip_id)
        return ConditionOut(conditions=rows, record=_record(
            "set_condition", args.actor_id, True, before=({"conditions": before} if before else None),
            after=item.model_dump(mode="json")))


def set_buffer_minutes(args: SetBufferIn) -> BufferOut:
    """Persist the handling buffer. Deadlines stay; only the recommended time moves. Reset restores 30.

    trip_id 가 있으면 그 여행에만 적용(여행별 값), 없으면 전역 기본값(하위호환). 여행별 값이 없는 여행은 전역 기본값을 따른다.
    """
    trip = args.trip_id
    with db.connect() as conn:
        allowed = (_member(conn, args.actor_id, args.room_id) if args.room_id is not None
                   else conn.execute("SELECT 1 FROM users WHERE id=?", (args.actor_id,)).fetchone() is not None)
        # 여행별 설정은 그 여행의 예약을 볼 수 있는 사람만 (없는 여행과 접근 불가 여행은 구분하지 않는다)
        if allowed and trip is not None and not _trip_allowed(conn, args.actor_id, args.room_id, trip):
            allowed = False
        if not allowed:
            return _error(BufferOut, "set_buffer_minutes", args.actor_id)
        key = f"buffer_minutes:{trip}" if trip else "buffer_minutes"
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if row is None and trip:  # 여행별 값이 없었다면 전역 기본값이 적용 중이었다
            row = conn.execute("SELECT value FROM settings WHERE key='buffer_minutes'").fetchone()
        old = int(row[0]) if row else seed.BUFFER_MINUTES
        conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(args.buffer_minutes)))
    from mcp_server.calc.data import InMemoryData, get_data_source
    source = get_data_source()
    if isinstance(source, InMemoryData):  # local demo mode keeps the value on the in-memory source
        source.set_buffer(args.buffer_minutes, trip)
    scope = f"여행 {trip}" if trip else "전역 기본값"
    return BufferOut(buffer_minutes=args.buffer_minutes, trip_id=trip, record=_record(
        "set_buffer_minutes", args.actor_id, True,
        before={"buffer_minutes": old, **({"trip_id": trip} if trip else {})},
        after={"buffer_minutes": args.buffer_minutes, **({"trip_id": trip} if trip else {})}
    ).model_copy(update={"input_summary": f"set_buffer_minutes {scope} {args.buffer_minutes}분", "basis": [BasisStep(
        title="처리 여유 시간 변경", inputs=[f"적용 범위: {scope}", f"이전 {old}분"],
        rule="여행별 값이 있으면 그 값, 없으면 전역 기본값. 실제 마감은 바뀌지 않는다",
        result=f"{args.buffer_minutes}분")]}))


def get_conditions(args: TripIdIn) -> ConditionOut:
    from contracts.models import Condition
    with db.connect() as conn:
        if not _trip_allowed(conn, args.actor_id, args.room_id, args.trip_id):
            return _error(ConditionOut, "get_conditions", args.actor_id)
        rows = [Condition.model_validate_json(r[0]) for r in conn.execute("SELECT payload FROM conditions")
                if Condition.model_validate_json(r[0]).trip_id == args.trip_id]
        return ConditionOut(conditions=rows, record=_record("get_conditions", args.actor_id, True))


def _tasks(conn):
    return [WaitTask.model_validate_json(row[0]) for row in conn.execute("SELECT payload FROM wait_tasks")]


def _pending_outbox(conn, task_id):
    return conn.execute("SELECT 1 FROM notification_outbox WHERE task_id=? AND state='pending'",
                        (task_id,)).fetchone() is not None


def _end_task(conn, task, reason):
    task.status = WaitTaskStatus.CANCELLED
    task.end_reason = reason
    conn.execute("UPDATE wait_tasks SET payload=? WHERE id=?", (task.model_dump_json(), task.id))
    conn.execute("UPDATE notification_outbox SET state='cancelled' WHERE task_id=? AND state='pending'",
                 (task.id,))


def _end_reservation_tasks(conn, rid, reason):
    for task in _tasks(conn):
        if task.reservation_id == rid and (task.status == WaitTaskStatus.PENDING
                                            or _pending_outbox(conn, task.id)):
            _end_task(conn, task, reason)


def create_wait_task(args: CreateWaitTaskIn) -> WaitTaskOut:
    with db.connect() as conn:
        reservation = _reservation(conn, args.reservation_id)
        if (not reservation or reservation.location.kind != LocationKind.ROOM
                or not _member(conn, args.actor_id, reservation.location.room_id)
                or args.room_id != reservation.location.room_id
                or (args.target_user_id and not _member(conn, args.target_user_id, args.room_id))):
            return _error(WaitTaskOut, "create_wait_task", args.actor_id)
        key = dedupe.wait_task_key(args.reservation_id, args.target_user_id, args.check_at)
        row = conn.execute("SELECT payload FROM wait_tasks WHERE dedupe_key=?", (key,)).fetchone()
        if row:
            return WaitTaskOut(tasks=[WaitTask.model_validate_json(row[0])], deduplicated=True,
                               record=_record("create_wait_task", args.actor_id, True))
        task = WaitTask(id=str(uuid.uuid4()), room_id=args.room_id, reservation_id=args.reservation_id,
                        target_user_id=args.target_user_id, run_at=clock.to_kst(args.check_at),
                        last_wait_at=args.last_wait_at, dedupe_key=key, created_by=args.actor_id)
        conn.execute("INSERT INTO wait_tasks VALUES (?,?,?)", (task.id, task.model_dump_json(), key))
        return WaitTaskOut(tasks=[task], record=_record("create_wait_task", args.actor_id, True,
                                                       after={"task_id": task.id}))


def list_wait_tasks(args: ListWaitTasksIn) -> WaitTaskOut:
    with db.connect() as conn:
        if args.room_id and not _member(conn, args.actor_id, args.room_id):
            return _error(WaitTaskOut, "list_wait_tasks", args.actor_id)
        if args.reservation_id:
            reservation = _reservation(conn, args.reservation_id)
            if not reservation or not _view(conn, args.actor_id, args.room_id, reservation):
                return _error(WaitTaskOut, "list_wait_tasks", args.actor_id)
        tasks = [t for t in _tasks(conn) if (args.reservation_id is None or t.reservation_id == args.reservation_id)
                 and _member(conn, args.actor_id, t.room_id)
                 and (args.room_id is None or args.room_id == t.room_id)]
        return WaitTaskOut(tasks=tasks, record=_record("list_wait_tasks", args.actor_id, True))


def _buffer_minutes(trip_id=None):
    """The user-adjustable buffer lives on the calculation data source (T15). Per-trip value, else global default."""
    from mcp_server.calc.data import get_data_source
    source = get_data_source()
    if hasattr(source, "buffer_for"):
        return source.buffer_for(trip_id)
    return getattr(source, "buffer_minutes", seed.BUFFER_MINUTES)


def _deadline_content(reservation, now):
    """Reminder content from the calculation engine, so chat and calc agree."""
    from mcp_server.calc.deadlines import DecisionKind, calc_deadlines

    buffer = _buffer_minutes(reservation.trip_id)
    cancel = calc_deadlines(reservation, [], [], now=now, buffer_minutes=buffer).get(DecisionKind.CANCEL)
    content = {"at": now.isoformat(), "buffer_minutes": buffer,
               "current_fee_krw": cancel.current_fee_krw if cancel else None,
               "current_deadline_at": cancel.deadline_at.isoformat() if cancel and cancel.deadline_at else None,
               "current_recommended_at": cancel.last_wait_at.isoformat() if cancel and cancel.last_wait_at else None,
               "cancel_status": cancel.status.value if cancel else None}
    tiers = sorted(reservation.policy.cancel, key=lambda t: t.deadline)
    free = next((tier for tier in tiers if tier.is_free), None)
    if free is None:
        return {"status": "condition_unknown", **content}
    remaining = now < free.deadline
    return {"status": "awaiting_reply" if remaining else "free_cancellation_ended",
            "recommended_at": (free.deadline - timedelta(minutes=buffer)).isoformat(),
            "deadline_at": free.deadline.isoformat(), "fee_krw": content["current_fee_krw"], **content}


def _run_due_task(conn, task, now):
    reservation = _reservation(conn, task.reservation_id)
    if not reservation:
        _end_task(conn, task, "reservation_missing")
        return
    if (reservation.location.kind != LocationKind.ROOM
            or reservation.location.room_id != task.room_id):
        _end_task(conn, task, "reservation_location_changed")
        return
    row = conn.execute("SELECT payload FROM attendances WHERE trip_id=? AND user_id=?",
                       (reservation.trip_id, task.target_user_id)).fetchone() if task.target_user_id else None
    attendance = Attendance.model_validate_json(row[0]) if row else None
    if attendance and attendance.status != AttendanceStatus.PENDING:
        _end_task(conn, task, "reply_received")
        return
    key = dedupe.notification_key(task.room_id, None, "wait_unanswered", task.reservation_id, task.id)
    content = _deadline_content(reservation, now)
    content["target_user_id"] = task.target_user_id
    conn.execute("INSERT OR IGNORE INTO notification_outbox VALUES (?,?,?,?,?,?,?)",
                 (key, task.id, task.room_id, task.reservation_id,
                  json.dumps(content, ensure_ascii=False), "pending", now.isoformat()))
    task.status = WaitTaskStatus.DONE
    task.payload = {"notification_key": key, **content}
    conn.execute("UPDATE wait_tasks SET payload=? WHERE id=?", (task.model_dump_json(), task.id))


def run_due_wait_tasks(args: RunDueIn) -> WaitTaskOut:
    now = clock.now()
    changed, failed = [], []
    with db.connect() as conn:
        if args.room_id is not None and not _member(conn, args.actor_id, args.room_id):
            return _error(WaitTaskOut, "run_due_wait_tasks", args.actor_id)
        for task in _tasks(conn):
            if (task.status != WaitTaskStatus.PENDING or task.run_at > now
                    or (args.room_id is not None and task.room_id != args.room_id)
                    or not _member(conn, args.actor_id, task.room_id)):
                continue
            # One failing task must not stop the others or leave half-written state.
            conn.execute("SAVEPOINT wait_task")
            try:
                _run_due_task(conn, task, now)
                conn.execute("RELEASE SAVEPOINT wait_task")
            except Exception as exc:  # recorded as FAILED, never shown as success
                conn.execute("ROLLBACK TO SAVEPOINT wait_task")
                conn.execute("RELEASE SAVEPOINT wait_task")
                task.status = WaitTaskStatus.FAILED
                task.payload = {"error": f"{type(exc).__name__}: {exc}", "failed_at": now.isoformat()}
                conn.execute("UPDATE wait_tasks SET payload=? WHERE id=?", (task.model_dump_json(), task.id))
                failed.append(task.id)
            changed.append(task)
    if failed:
        message = "wait task failed: " + ", ".join(failed)
        return WaitTaskOut(ok=False, error=message, error_code=ErrorCode.TOOL_FAILURE, tasks=changed,
                           record=_record("run_due_wait_tasks", args.actor_id, False, error=message,
                                          after={"failed_task_ids": failed}))
    return WaitTaskOut(tasks=changed, record=_record("run_due_wait_tasks", args.actor_id, True))


def pending_user_ids(conn, reservation) -> list[str]:
    """아직 응답하지 않은(미정) 참석자 id. 여행에 연결되지 않은 예약은 빈 목록."""
    rows = conn.execute("SELECT payload FROM attendances WHERE trip_id=?", (reservation.trip_id,)).fetchall()
    return sorted(a.user_id for a in (Attendance.model_validate_json(r[0]) for r in rows)
                  if a.status == AttendanceStatus.PENDING)


def pending_notifications():
    """Backend-only chat handoff. These rows have not been sent."""
    with db.connect() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT dedupe_key,task_id,room_id,reservation_id,payload FROM notification_outbox WHERE state='pending'")]


def prepare_notification_delivery(key: str):
    """Recheck reply and current deadline immediately before chat delivery."""
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM notification_outbox WHERE dedupe_key=? AND state='pending'",
                           (key,)).fetchone()
        if not row:
            return None
        task_row = conn.execute("SELECT payload FROM wait_tasks WHERE id=?", (row["task_id"],)).fetchone()
        task = WaitTask.model_validate_json(task_row[0]) if task_row else None
        reservation = _reservation(conn, row["reservation_id"])
        if (not task or task.status != WaitTaskStatus.DONE or not reservation
                or reservation.location.kind != LocationKind.ROOM
                or reservation.location.room_id != row["room_id"]):
            conn.execute("UPDATE notification_outbox SET state='cancelled' WHERE dedupe_key=?", (key,))
            return None
        attendance_row = conn.execute("SELECT payload FROM attendances WHERE trip_id=? AND user_id=?",
                                      (reservation.trip_id, task.target_user_id)).fetchone() if task.target_user_id else None
        attendance = Attendance.model_validate_json(attendance_row[0]) if attendance_row else None
        if attendance and attendance.status != AttendanceStatus.PENDING:
            _end_task(conn, task, "reply_received")
            return None
        content = _deadline_content(reservation, clock.now())
        content["target_user_id"] = task.target_user_id
        queued = json.loads(row["payload"])
        stage = queued.get("stage", 1)
        # 독촉 단계는 발송 직전에 단계 조건을 다시 확인한다: 규정 확인됨, 기한 존재,
        # 2차는 마감 전, 3차는 마감 도달. 대기열에 넣은 뒤 마감이 연장·삭제됐다면 보내지 않고 접는다.
        stale = False
        if stage > 1:
            stale = (not reservation.policy.registered or not content.get("deadline_at")
                     or (stage == 2 and content["status"] != "awaiting_reply")
                     or (stage == 3 and content["status"] != "free_cancellation_ended"))
        if stale:
            conn.execute("UPDATE notification_outbox SET state='cancelled' WHERE dedupe_key=?", (key,))
            return None
        if stage > 1:
            content.update({k: queued[k] for k in ("stage", "card_type", "organizer_id") if k in queued})
            if stage == 3:
                content["pending_user_ids"] = pending_user_ids(conn, reservation)
                content["auto_absent_applied"] = False
        conn.execute("UPDATE notification_outbox SET payload=? WHERE dedupe_key=?",
                     (json.dumps(content, ensure_ascii=False), key))
        return {"dedupe_key": key, "room_id": row["room_id"],
                "reservation_id": row["reservation_id"], "content": content}


def acknowledge_notification_delivery(key: str) -> Notification | None:
    """Chat adapter calls only after its idempotent send succeeded."""
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM notification_outbox WHERE dedupe_key=?", (key,)).fetchone()
        if not row or row["state"] == "cancelled":
            return None
        existing = conn.execute("SELECT payload FROM notifications WHERE dedupe_key=?", (key,)).fetchone()
        if existing:
            return Notification.model_validate_json(existing[0])
        if row["state"] != "pending":
            return None
        queued = json.loads(row["payload"])
        notification = Notification(id=str(uuid.uuid4()), room_id=row["room_id"],
                                    card_type=queued.get("card_type", "wait_unanswered"),
                                    reservation_id=row["reservation_id"],
                                    dedupe_key=key, sent_at=clock.now(), content=queued)
        conn.execute("INSERT INTO notifications VALUES (?,?,?)",
                     (notification.id, notification.model_dump_json(), key))
        conn.execute("UPDATE notification_outbox SET state='delivered' WHERE dedupe_key=?", (key,))
        return notification


def end_wait_task(args: EndWaitTaskIn) -> WaitTaskOut:
    if not args.reason.strip():
        return _error(WaitTaskOut, "end_wait_task", args.actor_id, ErrorCode.INVALID_INPUT)
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM wait_tasks WHERE id=?", (args.task_id,)).fetchone()
        task = WaitTask.model_validate_json(row[0]) if row else None
        if not task or not _member(conn, args.actor_id, task.room_id) or (args.room_id and args.room_id != task.room_id):
            return _error(WaitTaskOut, "end_wait_task", args.actor_id)
        # DONE(1차 알림 후 독촉 진행 중)도 종료할 수 있어야 '더 기다리지 마'가 2·3차 독촉을 멈춘다.
        changed = task.status in (WaitTaskStatus.PENDING, WaitTaskStatus.DONE) or _pending_outbox(conn, task.id)
        if changed:
            _end_task(conn, task, args.reason)
        return WaitTaskOut(tasks=[task], deduplicated=not changed,
                           record=_record("end_wait_task", args.actor_id, True))


def retry_wait_task(args: WaitTaskIdIn) -> WaitTaskOut:
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM wait_tasks WHERE id=?", (args.task_id,)).fetchone()
        task = WaitTask.model_validate_json(row[0]) if row else None
        if not task or not _member(conn, args.actor_id, task.room_id):
            return _error(WaitTaskOut, "retry_wait_task", args.actor_id)
        if task.status != WaitTaskStatus.FAILED:
            return WaitTaskOut(tasks=[task], deduplicated=True,
                               record=_record("retry_wait_task", args.actor_id, True))
        task.status = WaitTaskStatus.PENDING
        task.payload = {"retried_after": task.payload.get("error")}
        conn.execute("UPDATE wait_tasks SET payload=? WHERE id=?", (task.model_dump_json(), task.id))
    result = run_due_wait_tasks(RunDueIn(actor_id=args.actor_id, room_id=task.room_id))
    result.tasks = [t for t in result.tasks if t.id == task.id] or result.tasks
    return result


HANDLERS = {name: globals()[name] for name in (
    "check_duplicate", "save_reservation", "correct_reservation", "get_reservation",
    "list_reservations", "move_reservation", "record_reservation_action",
    "record_attendance", "get_attendance", "set_condition", "get_conditions", "set_buffer_minutes",
    "create_wait_task", "list_wait_tasks", "run_due_wait_tasks", "end_wait_task", "retry_wait_task")}
HANDLERS.update(complete_draft=drafts.complete_draft, list_drafts=drafts.list_drafts, discard_draft=drafts.discard_draft)
