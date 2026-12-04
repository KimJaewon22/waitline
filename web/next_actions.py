"""F06 참석 안내와 특정 수신자에게 보내는 응답 요청."""
from contracts import dedupe, seed
from contracts.models import AttendanceStatus, LocationKind
from contracts.tool_specs import ErrorCode, LastWaitIn, SendMessageIn, TripIdIn
from mcp_server.calc import tools as calc
from mcp_server.chat import tools as chat
from mcp_server.chat.service import ROOMS, USERS, demo
from mcp_server.store import tools as store

from .conversation import select_reservation


def _attendance(actor, room, trip):
    if demo.store_mode == "team":
        try:
            result = store.get_attendance(TripIdIn(actor_id=actor, room_id=room, trip_id=trip))
        except NotImplementedError as exc:
            raise RuntimeError("팀 참석 조회 도구가 연결되면 확정 인원과 응답 대상을 확인할 수 있어요.") from exc
        except Exception as exc:
            raise RuntimeError("팀 참석 현황을 불러오지 못했어요. 잠시 후 다시 확인해 주세요.") from exc
        if not result.ok:
            raise RuntimeError("현재 권한과 팀 저장소에서 참석 현황을 확인할 수 없어요.")
        rows = result.attendances
    else:
        rows = seed.ATTENDANCES

    # A trip can span rooms. Only use responses from the applicable room and its members.
    people = {}
    for row in rows:
        if row.trip_id != trip or (room and room != row.room_id):
            continue
        group = ROOMS.get(row.room_id)
        if group is None:
            if room or row.user_id != actor or row.room_id is not None:
                continue
        elif actor not in group.member_ids or row.user_id not in group.member_ids:
            continue
        if row.user_id in people and people[row.user_id] != row.status:
            raise RuntimeError("같은 일행의 참석 응답이 서로 달라요. 최신 상태를 먼저 확인해 주세요.")
        people[row.user_id] = row.status
    return people


def _add_person_time(actor, room, rid):
    """인원 추가 결정의 권장 처리 시각 문구. 시각은 계산 엔진 결과만 쓰고 여기서 계산하지 않는다."""
    try:
        result = calc.calc_last_wait(LastWaitIn(actor_id=actor, room_id=room, reservation_id=rid))
    except Exception:
        return ""
    if not result.ok:
        return ""
    for decision in result.decisions:
        if decision.kind == "add_person" and decision.last_wait_at:
            return f" 권장 처리 시각은 {decision.last_wait_at.month}월 {decision.last_wait_at.day}일 {decision.last_wait_at:%H:%M}이에요."
    return ""


def suggestions(actor, room, rid):
    try:
        reservation = select_reservation(actor, room, rid)
    except RuntimeError as exc:
        return {"pending": [], "notes": [str(exc)]}
    return for_visible_reservation(actor, room, reservation)


def for_visible_reservation(actor, room, reservation):
    pending, notes = [], []
    result = {"pending": pending, "notes": notes}
    group = reservation["location"]["room_id"]
    trip = reservation["trip_id"]
    if not trip:
        notes.append("예약에 연결된 여행을 먼저 확인해 주세요.")
        return result
    try:
        people = _attendance(actor, group, trip)
    except RuntimeError as exc:
        notes.append(str(exc))
        return result
    if not people:
        notes.append("이 여행에 등록된 참석 응답을 확인한 뒤 진행해 주세요.")
        return result

    confirmed = sum(status == AttendanceStatus.YES for status in people.values())
    minimum = reservation["min_participants"]
    booked = reservation["party_size"]
    if minimum is not None and confirmed < minimum:
        notes.append(f"최소 {minimum}명이 필요한 예약에 현재 {confirmed}명이 참석을 확정했어요. "
                     f"{minimum - confirmed}명의 참석 여부를 더 확인한 뒤 진행해 주세요.")
    else:
        notes.append(f"이 여행에서 참석을 확정한 인원은 {confirmed}명이에요.")
    if booked is not None:
        if confirmed > booked:
            notes.append(f"업체 예약은 {booked}명이에요. {confirmed - booked}명 추가가 가능한지 업체에 확인해 주세요."
                         + _add_person_time(actor, room, reservation["id"]))
        elif confirmed < booked:
            notes.append(f"업체 예약은 {booked}명이에요. 참석 확정 인원이 정해지면 예약 인원을 확인해 주세요.")
        else:
            notes.append(f"업체 예약 인원은 {booked}명이에요.")

    if group and room == group:
        pending.extend({"id": user_id, "name": USERS[user_id].name if user_id in USERS else user_id}
                       for user_id, status in people.items()
                       if user_id != actor and status == AttendanceStatus.PENDING)
    elif group:
        notes.append("응답 요청을 보내려면 이 예약을 관리하는 단체방을 여세요.")
    elif reservation["location"]["kind"] == LocationKind.PERSONAL:
        notes.append("개인 예약의 참석 여부는 일행에게 따로 확인해 주세요.")
    return result


def request_reply(actor, room, rid, target_id):
    # Re-read status at dispatch, even if a previously rendered button remains on screen.
    with demo.lock:
        guide = suggestions(actor, room, rid)
        target = next((p for p in guide["pending"] if p["id"] == target_id), None)
        if target is None:
            raise ValueError("이 채팅에서 응답 요청을 보낼 수 있는 미정 일행을 확인해 주세요. "
                             + " ".join(guide["notes"]))
        reservation = select_reservation(actor, room, rid)
        sent = chat.send_message(SendMessageIn(
            actor_id=actor, room_id=room, user_id=target_id, reservation_id=rid,
            text=f"{target['name']}님, ‘{reservation['name']}’에 참석할 수 있는지 알려 주세요.",
            dedupe_key=dedupe.make_key("attendance-reply-request", reservation["trip_id"], rid, target_id),
        ))
        if not sent.ok or not sent.delivered:
            if sent.error_code == ErrorCode.PERMISSION_DENIED:
                raise PermissionError("현재 채팅에서 답변을 요청할 권한이 없어요.")
            raise RuntimeError("답변 요청을 전달하지 못했어요.")
        if sent.deduplicated:
            return f"{target['name']}님에게 이미 답변을 요청했어요."
        return f"{target['name']}님에게 이 채팅방에서 참석 답변을 요청했어요."
