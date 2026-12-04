"""Local demonstration state. The web server and a separate MCP process each own one instance."""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from threading import RLock
from urllib.parse import urlsplit
from uuid import uuid4

from contracts import clock, dedupe, seed
from contracts.execution_log import ExecutionRecord
from contracts.models import (
    ActionKind, ActionRecord, LocationKind, ManagedLocation, Notification,
    Reservation, Source, SourceKind,
)
from contracts.tool_specs import (
    ActionIn, ChatOut, ErrorCode, ListReservationsIn, MoveLocationIn, ParseEventIn, ReservationIdIn,
    ReservationOut, SaveReservationIn,
)
from mcp_server.extract import tools as extract_tools
from mcp_server.store import db, scheduler, tools as store_tools

FIXTURES = Path(__file__).resolve().parents[2] / "testdata"
PRIVATE = "personal"
DENIED = "이 채팅방에서 요청을 처리할 수 없습니다."
ROOMS = {room.id: room for room in seed.ROOMS}
USERS = {user.id: user for user in seed.USERS}


class DemoState:
    """Seeded, process-local reservations and chat history for the judging console."""

    def __init__(self, *, store_mode=None,
                 confirmation_verifier: Callable[[str, Reservation, bytes], tuple[str, Source] | None] | None = None):
        # A trusted verifier must validate the cancellation (not mere booking), identity and source.
        self.confirmation_verifier = confirmation_verifier
        self.store_mode = os.getenv("BE_STORE_MODE", "local_demo") if store_mode is None else store_mode
        if self.store_mode not in {"local_demo", "team"}:
            raise ValueError("BE_STORE_MODE는 local_demo 또는 team이어야 합니다.")
        self.lock = RLock()
        self._load_seed()

    def _load_seed(self, scenario=None):
        rows = seed.RESERVATIONS if scenario is None else seed.scenario_reservations(scenario)
        self._reservations = {r.id: r.model_copy(deep=True) for r in rows}
        self._notifications = {}
        self._actions = {}
        self._management_links = {}
        self._logs = []

    def reset(self):
        with self.lock:
            self._load_seed()
            clock.set_now(seed.BASE_TIME)

    def reset_test(self, actor_id=None):
        """Only the explicit test reset button may reset a configured external test database."""
        with self.lock:
            actor_id = actor_id or seed.USER
            self.validate_room(actor_id, None)
            if self.store_mode == "team":
                try:
                    db.reset_to_seed()
                except Exception as exc:
                    message = "팀 테스트 DB 초기화에 실패했습니다."
                    self.log_result(actor_id, None, ExecutionRecord(tool="reset_to_seed", actor_id=actor_id,
                                    input_summary="명시적 테스트 초기화", ok=False, error=message))
                    raise RuntimeError(message) from exc
            self.reset()

    def check_test_actor(self, actor_id, room_id=None):
        """심사용 테스트 도구의 권한 (T26). 시각·초기화는 전체 상태를 바꾸므로 테스트 방(G01·G02)의
        구성원만 쓸 수 있고, 방을 지정하면 그 방의 구성원이어야 한다. BE_TEST_CONTROLS=0 이면 모두 막는다."""
        if os.getenv("BE_TEST_CONTROLS", "1") == "0":
            raise PermissionError(DENIED)
        self.validate_room(actor_id, room_id)
        if not any(actor_id in ROOMS[g].member_ids for g in ("G01", "G02")):
            raise PermissionError(DENIED)

    def reset_scenario(self, actor_id, scenario, room_id=None):
        """초기 상태 두 종류 중 하나로 되돌린다. team 모드에서는 DB 가 비어 있어도 시드를 먼저 넣는다."""
        with self.lock:
            self.check_test_actor(actor_id, room_id)
            scenario_rows = seed.scenario_reservations(scenario)  # 알 수 없는 값은 ValueError
            if self.store_mode == "team":
                try:
                    db.reset_to_seed()
                    self._apply_scenario_to_db(scenario_rows)
                except Exception as exc:
                    message = "팀 테스트 DB 초기화에 실패했습니다."
                    self.log_result(actor_id, room_id, ExecutionRecord(
                        tool="test_reset", actor_id=actor_id, input_summary=f"초기 상태 {scenario}", ok=False,
                        error=message))
                    raise RuntimeError(message) from exc
            self._load_seed(scenario)
            clock.set_now(seed.BASE_TIME)
            return [r.id for r in scenario_rows]

    @staticmethod
    def _apply_scenario_to_db(rows):
        """db.reset_to_seed() 가 넣은 기준 5건을 초기 상태에 맞게 더하고 뺀다 (store/db.py 는 건드리지 않는다)."""
        wanted = {r.id: r for r in rows}
        with db.connect() as conn:
            for base in seed.RESERVATIONS:
                if base.id not in wanted:
                    conn.execute("DELETE FROM reservations WHERE id=?", (base.id,))
            for r in rows:
                if conn.execute("SELECT 1 FROM reservations WHERE id=?", (r.id,)).fetchone() is None:
                    conn.execute("INSERT INTO reservations (id, payload, dedupe_key) VALUES (?, ?, ?)",
                                 (r.id, r.model_dump_json(), r.dedupe_key))

    def call_store(self, operation, args):
        """Run the actual team contract, exposing failed calls only to the requesting user."""
        if self.store_mode != "team":
            raise RuntimeError("팀 저장 모드에서만 호출할 수 있습니다.")
        try:
            result = getattr(store_tools, operation)(args)
        except NotImplementedError as exc:
            failure = RuntimeError(f"팀 저장 도구가 아직 연결되지 않았습니다 ({operation}).")
            cause = exc
        except Exception as exc:
            failure = RuntimeError(f"팀 저장 도구 실행에 실패했습니다 ({operation}).")
            cause = exc
        else:
            if result.ok:
                return result
            cause = None
            if result.error_code in (ErrorCode.PERMISSION_DENIED, ErrorCode.NOT_FOUND):
                failure = PermissionError(DENIED)
            elif result.error_code in (ErrorCode.INVALID_INPUT, ErrorCode.CONFLICT, ErrorCode.MISSING_INFO):
                failure = ValueError(f"팀 저장 도구가 요청을 처리하지 않았습니다 ({operation}).")
            else:
                failure = RuntimeError(f"팀 저장 도구 실행에 실패했습니다 ({operation}).")
        self.log_result(args.actor_id, None, ExecutionRecord(tool=operation, actor_id=args.actor_id,
                        input_summary="팀 저장 도구 요청", ok=False, error=str(failure)))
        raise failure from cause

    def _rows(self, actor, room=None):
        room = self.validate_room(actor, room)
        if self.store_mode == "team":
            args = ListReservationsIn(actor_id=actor, room_id=None if room == PRIVATE else room)
            rows = self.call_store("list_reservations", args).reservations
        else:
            rows = self._reservations.values()
        return [r for r in rows if self._visible(actor, r)
                and (room == PRIVATE or r.location.room_id == room)]

    def set_clock(self, at: datetime | None) -> dict:
        """at=None 이면 실제 시각으로 돌아온다."""
        with self.lock:
            if at is None:
                clock.reset()
            else:
                clock.set_now(at)
            try:
                if self.store_mode == "team":
                    # A separately running scheduler process follows the same test time.
                    db.save_clock_override(clock.now() if at is not None else None)
                scheduler.tick()
                ran, message = True, "시각을 변경하고 스케줄러에서 대기 작업을 확인했습니다."
            except NotImplementedError:
                ran, message = False, "시각을 변경했습니다. 팀 스케줄러가 아직 연결되지 않았습니다."
            except Exception:
                ran, message = False, "시각은 변경됐지만 대기 작업 확인에 실패했습니다."
            return {"now": clock.now().isoformat(), "scheduler_ran": ran, "message": message}

    def deliver_wait_outbox(self):
        """Deliver store-owned reminders to this web process after a fresh check."""
        if self.store_mode != "team":
            return
        with self.lock:
            for queued in store_tools.pending_notifications():
                try:
                    self._deliver_queued(queued)
                except Exception:  # 한 알림의 오류가 뒤따르는 알림 전달을 막지 않는다 (미전달로 남아 다음에 재시도)
                    continue

    def _deliver_queued(self, queued):
        ready = store_tools.prepare_notification_delivery(queued["dedupe_key"])
        if ready is None:
            return
        room = ready["room_id"]
        members = ROOMS[room].member_ids
        content = ready["content"]
        deadline = content.get("deadline_at")
        recommended = content.get("recommended_at")
        fmt = lambda value: datetime.fromisoformat(value).strftime("%m/%d %H:%M") if value else "미확인"
        if content["status"] == "free_cancellation_ended":
            text = f"답변이 아직 없습니다. 무료 취소 마감 {fmt(deadline)}이 지났습니다."
            fee, until = content.get("current_fee_krw"), content.get("current_deadline_at")
            if fee is not None and until:
                text += f" 지금 취소하면 수수료 {fee:,}원입니다 ({fmt(until)}까지)."
            text += " 현재 조건을 확인해 주세요."
        elif deadline and recommended:
            text = f"답변이 아직 없습니다. 처리 권장 {fmt(recommended)}, 실제 마감 {fmt(deadline)}입니다."
        else:
            text = "답변이 아직 없습니다. 예약 조건을 확인해 주세요."
        card_type, recipient = "wait_unanswered", None
        stage = content.get("stage", 1)
        who = USERS[content["target_user_id"]].name if content.get("target_user_id") in USERS else "참석자"
        if stage == 2:
            card_type = content["card_type"]
            text = (f"[2차 독촉] {who}님의 응답이 아직 없습니다. 처리 권장 {fmt(recommended)}이 되었고 "
                    f"실제 무료 취소 마감은 {fmt(deadline)}입니다. 서둘러 답해 주세요.")
        elif stage == 3:
            card_type, recipient = content["card_type"], content["organizer_id"]
            names = ", ".join(USERS[u].name for u in content.get("pending_user_ids", []) if u in USERS) or who
            text = (f"[주최자 안내] 무료 취소 마감 {fmt(deadline)}까지 응답하지 않은 사람: {names}. "
                    "자동으로 불참 처리하거나 취소하지 않았습니다. 직접 확인하고 결정해 주세요.")
            fee, until = content.get("current_fee_krw"), content.get("current_deadline_at")
            if fee is not None and until:
                text += f" 지금 취소하면 수수료 {fee:,}원입니다 ({fmt(until)}까지)."
        sent = self.notify(members[0], room, recipient, card_type,
                           ready["reservation_id"], {**content, "text": text, "sender": "assistant"},
                           ready["dedupe_key"], tool="send_message")
        if sent.ok and sent.delivered:
            store_tools.acknowledge_notification_delivery(ready["dedupe_key"])

    def validate_room(self, actor, room):
        room = room or PRIVATE
        if actor not in USERS:
            raise PermissionError(DENIED)
        if room != PRIVATE and (room not in ROOMS or actor not in ROOMS[room].member_ids):
            raise PermissionError(DENIED)
        return room

    @staticmethod
    def _visible(actor, r: Reservation):
        if r.location.kind == LocationKind.ROOM:
            room = ROOMS.get(r.location.room_id)
            return room is not None and actor in room.member_ids
        return r.owner_id == actor

    def _reservation(self, actor, room, rid, *, personal_overview=False):
        room = self.validate_room(actor, room)
        if self.store_mode == "team":
            args = ReservationIdIn(actor_id=actor, room_id=None if room == PRIVATE else room,
                                   reservation_id=rid)
            r = self.call_store("get_reservation", args).reservation
        else:
            r = self._reservations.get(rid)
        if r is None or r.id != rid or not self._visible(actor, r):
            raise PermissionError(DENIED)
        if room != (r.location.room_id or PRIVATE) and not (room == PRIVATE and personal_overview):
            raise PermissionError(DENIED)
        return r

    def check_reservation(self, actor, room, rid):
        with self.lock:
            self._reservation(actor, room, rid, personal_overview=True)

    def overview(self, actor_id):
        with self.lock:
            return [r.model_dump(mode="json") for r in self._rows(actor_id)]

    def log_result(self, actor_id, room_id, record: ExecutionRecord | None, *, recipient=None):
        with self.lock:
            room = self.validate_room(actor_id, room_id)
            if record is not None:
                audience = actor_id if room == PRIVATE else recipient
                self._logs.append((room, audience, record.model_copy(deep=True)))

    def state(self, actor_id, room_id=None) -> dict:
        with self.lock:
            room = self.validate_room(actor_id, room_id)
            viewable = self._rows(actor_id, room)
            visible = [r for r in viewable if (r.location.room_id or PRIVATE) == room]
            ids = {r.id for r in viewable}
            return {
                "now": clock.now().isoformat(),
                "store_mode": self.store_mode,
                "users": [u.model_dump(mode="json") for u in seed.USERS
                          if u.id in (seed.USER, seed.JISU, seed.MINSU, seed.MOM)],
                "rooms": [{"id": r.id, "name": r.name} for r in seed.ROOMS if actor_id in r.member_ids],
                "reservations": [r.model_dump(mode="json") for r in visible],
                "overview": [r.model_dump(mode="json") for r in viewable],
                "messages": [m.model_dump(mode="json") for m in self._notifications.values()
                             if m.room_id == room and m.user_id in (None, actor_id)
                             and (not m.reservation_id or m.reservation_id in ids)],
                "actions": [a.model_dump(mode="json") for a in self._actions.values()
                            if a.reservation_id in ids],
                "logs": [log.model_dump(mode="json") for scope, target, log in self._logs
                         if scope == room and target in (None, actor_id)],
            }

    def notify(self, actor, room_id, recipient, kind, rid, content, key=None, *, tool):
        with self.lock:
            room = self.validate_room(actor, room_id)
            if room == PRIVATE:
                if recipient not in (None, actor):
                    raise PermissionError(DENIED)
                recipient = actor
            elif recipient is not None and recipient not in ROOMS[room].member_ids:
                raise PermissionError(DENIED)
            if rid:
                self._reservation(actor, room, rid, personal_overview=True)
            trigger = key or json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            scoped_key = dedupe.notification_key(room, recipient, kind, rid, trigger)
            existing = self._notifications.get(scoped_key)
            if existing is None:
                self._notifications[scoped_key] = Notification(
                    id=uuid4().hex, room_id=room, user_id=recipient, card_type=kind,
                    reservation_id=rid, dedupe_key=scoped_key, sent_at=clock.now(), content=deepcopy(content))
            notification = self._notifications[scoped_key]
            record = ExecutionRecord(tool=tool, actor_id=actor, input_summary=kind, ok=True,
                                     after={"notification_id": notification.id, "deduplicated": existing is not None})
            self.log_result(actor, room, record, recipient=recipient)
            return ChatOut(delivered=True, deduplicated=existing is not None,
                           notification=notification.model_copy(deep=True), record=record)

    def add_text(self, actor_id, room_id, text, *, sender="user", source=""):
        if not text.strip():
            raise ValueError("메시지를 입력해 주세요.")
        return self.notify(actor_id, room_id, None, "message", None,
                           {"text": text, "sender": sender, "actor_id": actor_id, "source": source}, uuid4().hex,
                           tool="web_message").model_dump(mode="json")

    def add_card(self, actor_id, room_id, reservation: dict, *, text="", source="테스트 기준 데이터"):
        with self.lock:
            r = self._reservation(actor_id, room_id, reservation.get("id"), personal_overview=True)
            payload = {"card": r.model_dump(mode="json"), "text": text,
                       "source": source, "sender": "assistant"}
            self.notify(actor_id, room_id, None, "reservation", r.id, payload,
                        uuid4().hex, tool="send_card")

    def inject_event(self, actor_id, room_id=None, event_id="IMPORT-001"):
        with self.lock:
            if self.validate_room(actor_id, room_id) != PRIVATE or actor_id != seed.R06_AFTER_IMPORT.owner_id:
                raise PermissionError(DENIED)
            if event_id != seed.EVENTS[0]["event_id"]:
                raise ValueError("등록되지 않은 테스트 이벤트입니다.")
            rid = seed.R06_AFTER_IMPORT.id
            existing = next((item for item in self._rows(actor_id) if item.id == rid), None)
            repeated = existing is not None
            if existing is None:
                try:
                    payload = json.loads((FIXTURES / "R06/event.json").read_text(encoding="utf-8"))
                except (OSError, ValueError) as exc:
                    raise RuntimeError("테스트 이벤트 파일을 읽지 못했습니다.") from exc
                if payload != seed.EVENTS[0]:
                    raise ValueError("테스트 이벤트가 기준 자료와 일치하지 않습니다.")
                try:
                    parsed = extract_tools.parse_event(ParseEventIn(actor_id=actor_id, event_id=event_id,
                                                                    payload=payload))
                except NotImplementedError:
                    r = seed.R06_AFTER_IMPORT.model_copy(deep=True)
                else:
                    draft = parsed.reservation_draft
                    if (not parsed.ok or draft is None or draft.id != rid or draft.owner_id != actor_id
                            or draft.location.kind != LocationKind.UNASSIGNED
                            or draft.external_ref != payload["external_ref"] or not draft.source.simulated):
                        raise ValueError("연동 시뮬레이션 이벤트를 확인하지 못했습니다.")
                    r = draft.model_copy(deep=True)
                r.dedupe_key = dedupe.reservation_key(r.external_ref, r.source.ref)
                if self.store_mode == "team":
                    write = self.call_store("save_reservation", SaveReservationIn(actor_id=actor_id, reservation=r))
                    if write.reservation is None or write.reservation.id != rid:
                        raise RuntimeError("팀 저장 도구에서 저장한 예약을 확인하지 못했습니다.")
                    repeated = write.deduplicated
                else:
                    self._reservations[rid] = r
            r = self._reservation(actor_id, PRIVATE, rid, personal_overview=True)
            if r.location.kind == LocationKind.UNASSIGNED:
                self.notify(actor_id, PRIVATE, actor_id, "import", rid,
                            {"text": "연동 시뮬레이션으로 제주 렌터카를 받았습니다. 저장 위치를 선택해 주세요.",
                             "sender": "assistant"}, dedupe.event_key(event_id), tool="send_card")
            record = ExecutionRecord(tool="inject_mock_event", actor_id=actor_id, input_summary=event_id,
                                     ok=True, after={"reservation_id": rid, "deduplicated": repeated},
                                     sources=[r.source])
            self.log_result(actor_id, PRIVATE, record)
            return ReservationOut(reservation=r, deduplicated=repeated,
                                  record=record).model_dump(mode="json")

    def place_event(self, actor_id, to_room_id):
        with self.lock:
            room = self.validate_room(actor_id, to_room_id)
            rid = seed.R06_AFTER_IMPORT.id
            r = self._reservation(actor_id, PRIVATE, rid, personal_overview=True)
            if r.owner_id != actor_id:
                raise PermissionError(DENIED)
            location = (ManagedLocation(kind=LocationKind.PERSONAL) if room == PRIVATE else
                        ManagedLocation(kind=LocationKind.ROOM, room_id=room))
            same = r.location == location
            if not same:
                if r.location.kind != LocationKind.UNASSIGNED:
                    raise ValueError("이미 저장 위치를 선택했습니다.")
                if self.store_mode == "team":
                    args = MoveLocationIn(actor_id=actor_id, reservation_id=rid,
                                          to_room_id=None if room == PRIVATE else room)
                    self.call_store("move_reservation", args)
                    r = self._reservation(actor_id, PRIVATE, rid, personal_overview=True)
                    if r.location != location:
                        raise RuntimeError("팀 저장 도구에서 변경한 위치를 확인하지 못했습니다.")
                else:
                    r.location = location
                    r.version += 1
            self.notify(actor_id, room, None, "placement", rid,
                        {"text": "제주 렌터카를 이 채팅에 저장했습니다. 출처는 연동 시뮬레이션입니다.",
                         "sender": "assistant"}, r.source.ref, tool="send_card")
            record = ExecutionRecord(tool="demo_place_event", actor_id=actor_id, input_summary=rid,
                                     ok=True, after={"location": room, "deduplicated": same})
            self.log_result(actor_id, PRIVATE, record)
            return ReservationOut(reservation=r, record=record, deduplicated=same).model_dump(mode="json")

    def record_action(self, actor_id, room_id, reservation_id, kind, *, evidence_bytes=None):
        with self.lock:
            room = self.validate_room(actor_id, room_id)
            r = self._reservation(actor_id, room, reservation_id, personal_overview=True)
            if self.store_mode != "team" and actor_id != r.owner_id:
                raise PermissionError(DENIED)
            kind = ActionKind(kind)
            source = None
            if kind == ActionKind.CONFIRMATION_EVIDENCE:
                source = self._validate_evidence(actor_id, r, evidence_bytes)
            elif evidence_bytes is not None:
                raise ValueError("확인서 근거 기록에서 파일을 첨부해 주세요.")
            key = dedupe.make_key("demo-action", actor_id, r.id, kind.value, r.version,
                                  source.evidence if source else "")
            existing = self._actions.get(key)
            tool_name = "record_reservation_action" if self.store_mode == "team" else "demo_record_action"
            if existing is None or self.store_mode == "team":
                args = ActionIn(actor_id=actor_id, room_id=None if room == PRIVATE else room,
                                reservation_id=r.id, kind=kind, evidence=source, dedupe_key=key)
                if self.store_mode == "team":
                    result = self.call_store("record_reservation_action", args)
                    action = result.action
                    if (action is None or action.reservation_id != r.id or action.kind != kind
                            or action.actor_id != actor_id):
                        raise RuntimeError("팀 저장 도구에서 처리 이력을 확인하지 못했습니다.")
                    if kind == ActionKind.GUIDE_MANAGEMENT_PAGE and result.management_page_url:
                        url = result.management_page_url
                        try:
                            parts = urlsplit(url)
                            safe = (parts.scheme == "https" and bool(parts.hostname) and not parts.username
                                    and not parts.password and not any(ch.isspace() or ord(ch) < 32 for ch in url)
                                    and chr(92) not in url)
                        except ValueError:
                            safe = False
                        if safe:
                            self._management_links[key] = url
                else:
                    action = ActionRecord(id=uuid4().hex, reservation_id=r.id, kind=kind, actor_id=actor_id,
                                          recorded_at=clock.now(), evidence=source, dedupe_key=key)
                self._actions[key] = action
            action = self._actions[key]
            self.log_result(actor_id, room, ExecutionRecord(
                tool=tool_name, actor_id=actor_id, input_summary=kind.value, ok=True,
                after={"reservation_id": r.id, "kind": kind.value, "deduplicated": existing is not None},
                sources=[source] if source else []))
            response = action.model_dump(mode="json")
            if key in self._management_links:
                response["management_page_url"] = self._management_links[key]
            return response

    def _validate_evidence(self, actor_id, reservation, data):
        if not data:
            raise ValueError("선택한 예약과 일치하는 취소 확인서를 첨부해 주세요.")
        if reservation.id == "R01":
            path = FIXTURES / "R01/cancellation-confirmation.txt"
            doc = path.read_bytes() if path.is_file() else None
            if data == doc and reservation.name == seed.R01.name and reservation.use_date == seed.R01.use_date:
                return Source(kind=SourceKind.MANUAL, ref="testdata/R01/cancellation-confirmation.txt",
                              simulated=True, evidence="테스트 취소 확인서의 내용 일치 · SHA-256 " +
                              hashlib.sha256(data).hexdigest())
        if self.confirmation_verifier is not None:
            result = self.confirmation_verifier(actor_id, reservation.model_copy(deep=True), data)
            if result is not None:
                verified_id, source = result
                if (verified_id == reservation.id and isinstance(source, Source)
                        and source.ref.strip() and source.evidence.strip()):
                    return source
        raise ValueError("선택한 예약의 취소를 확인할 수 없어 근거로 기록하지 않았습니다.")


demo = DemoState()
