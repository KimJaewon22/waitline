"""빌더(MCP)에서 에이전트가 쓰는 도구 3개와 actor_id 서버 덮어쓰기.

get_context / list_room_members / search_reservations 는 계약(contracts/tool_specs.py)에 있고
pending.py 가 '준비 중'으로 막고 있던 도구다. 같은 이름의 핸들러를 HANDLERS 에 두면 그쪽이 우선한다.

권한 없는 방·예약은 존재 여부도 응답에 싣지 않는다 (T26). 로컬 시연(local_demo)과 팀(DB) 저장 모드를 모두 지원한다.
"""
from __future__ import annotations

import os
from functools import wraps
from typing import Callable, Dict, List

from contracts import clock, seed
from contracts.execution_log import ExecutionRecord
from contracts.models import Reservation, Room, User
from contracts.tool_specs import (Actor, ContextOut, ErrorCode, ListReservationsIn,
                                  ListReservationsOut, ListRoomMembersIn, MembersOut,
                                  SearchReservationsIn, TripSummary)

from .chat.service import demo
from .store import db, tools as store_tools

ENV_ACTOR = "BUILDER_ACTOR_ID"


def _record(tool: str, actor_id: str, ok: bool, summary: str = "", error: str | None = None) -> ExecutionRecord:
    return ExecutionRecord(tool=tool, input_summary=summary or tool, ok=ok, error=error, actor_id=actor_id)


def _denied(model, tool: str, actor_id: str):
    code = ErrorCode.PERMISSION_DENIED
    return model(ok=False, error=code.value, error_code=code,
                 record=_record(tool, actor_id, False, error=code.value))


def _team() -> bool:
    return demo.store_mode == "team"


def _users() -> Dict[str, User]:
    if _team():
        with db.connect() as conn:
            return {u.id: u for u in (User.model_validate_json(r[0]) for r in
                                      conn.execute("SELECT payload FROM users"))}
    return {u.id: u for u in seed.USERS}


def _rooms() -> Dict[str, Room]:
    if _team():
        with db.connect() as conn:
            return {r.id: r for r in (Room.model_validate_json(x[0]) for x in
                                      conn.execute("SELECT payload FROM rooms"))}
    return {r.id: r for r in seed.ROOMS}


def _is_test_clock() -> bool:
    if clock._override is not None:
        return True
    if _team():
        try:
            return db.load_clock_override() is not None
        except Exception:
            return False
    return False


def _accessible_reservations(actor_id: str) -> List[Reservation]:
    """개인 + 구성원인 방의 예약. 권한 판단은 저장 모듈과 같은 규칙을 쓴다."""
    if _team():
        out = store_tools.list_reservations(ListReservationsIn(actor_id=actor_id))
        return list(out.reservations) if out.ok else []
    return [r for r in demo._reservations.values() if demo._visible(actor_id, r)]


def get_context(args: Actor) -> ContextOut:
    tool = "get_context"
    users, rooms = _users(), _rooms()
    me = users.get(args.actor_id)
    if me is None:
        return _denied(ContextOut, tool, args.actor_id)
    mine = [r for r in rooms.values() if args.actor_id in r.member_ids]
    requested = None
    if args.room_id is not None:
        requested = next((r for r in mine if r.id == args.room_id), None)
        if requested is None:  # 없는 방과 구성원이 아닌 방을 구분하지 않는다
            return _denied(ContextOut, tool, args.actor_id)

    trips: Dict[str, TripSummary] = {}
    for r in _accessible_reservations(args.actor_id):
        if r.trip_id is None:
            continue
        t = trips.setdefault(r.trip_id, TripSummary(trip_id=r.trip_id, room_id=r.location.room_id))
        t.reservation_ids.append(r.id)
        t.reservation_names.append(r.name)
        if t.room_id is None:
            t.room_id = r.location.room_id
    now = clock.now()
    return ContextOut(now=now, is_test_clock=_is_test_clock(), actor=me, room=requested, rooms=mine,
                      trips=list(trips.values()),
                      record=_record(tool, args.actor_id, True,
                                     f"room={args.room_id or 'personal'}"))


def list_room_members(args: ListRoomMembersIn) -> MembersOut:
    tool = "list_room_members"
    room = _rooms().get(args.room_id)
    if room is None or args.actor_id not in room.member_ids:
        return _denied(MembersOut, tool, args.actor_id)
    users = _users()
    members = [users[i] for i in room.member_ids if i in users]
    q = (args.name_query or "").strip().casefold()
    if q:
        members = [u for u in members if q in u.name.casefold()]
    return MembersOut(members=members, record=_record(tool, args.actor_id, True, f"room={args.room_id}"))


def search_reservations(args: SearchReservationsIn) -> ListReservationsOut:
    result = store_tools.search_reservations(args.actor_id, args.query, args.room_id)
    if result.record is not None:
        result.record = result.record.model_copy(update={"tool": "search_reservations",
                                                         "input_summary": "search_reservations"})
    return result


HANDLERS: Dict[str, Callable] = {
    "get_context": get_context,
    "list_room_members": list_room_members,
    "search_reservations": search_reservations,
}


# ---------- actor_id 서버 덮어쓰기 ----------
def with_actor_override(fn: Callable) -> Callable:
    """환경 변수 BUILDER_ACTOR_ID 가 있으면 입력의 actor_id 를 그 값으로 바꿔 호출한다 (인자 값 무시).
    덮어썼다는 사실은 결과 record 에 남긴다. 환경 변수가 없으면 fn 을 그대로 부른다. 호출 시점에 읽는다."""
    @wraps(fn)
    def run(args):
        forced = os.environ.get(ENV_ACTOR, "").strip()
        if not forced:
            return fn(args)
        asked = args.actor_id
        result = fn(args.model_copy(update={"actor_id": forced}))
        record = getattr(result, "record", None) or ExecutionRecord(
            tool=getattr(fn, "__name__", "tool"), input_summary="", ok=getattr(result, "ok", True),
            actor_id=forced)
        note = "actor_overridden" + ("" if asked == forced else " (요청 actor_id 무시)")
        result.record = record.model_copy(update={
            "actor_id": forced,
            "input_summary": f"{record.input_summary} [{note}]".strip(),
            "after": {**(record.after or {}), "actor_overridden": True, "ignored_actor_id": asked,
                      "effective_actor_id": forced},
        })
        return result
    return run
