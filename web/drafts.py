"""Explicitly commit an actor/room-bound extraction draft through the team's store."""
from dataclasses import dataclass, field
from hashlib import sha256
import os
from uuid import uuid4
from pathlib import Path
from tempfile import NamedTemporaryFile

from contracts import dedupe
from contracts.execution_log import ExecutionRecord
from contracts.models import LocationKind, ManagedLocation, Reservation
from contracts.tool_specs import CheckDuplicateIn, DuplicateStatus, ReservationIdIn, SaveReservationIn
from mcp_server.chat.service import DENIED, PRIVATE, demo

ROOT = Path(__file__).resolve().parents[1]
UPLOADS = Path("output/web-uploads")
SUFFIXES = {".pdf", ".jpg", ".jpeg", ".png", ".txt"}


@dataclass(frozen=True)
class Draft:
    actor_id: str
    room_id: str | None
    reservation: Reservation
    content: bytes
    suffix: str
    draft_id: str = field(default_factory=lambda: "d_" + uuid4().hex[:12])


def _retain(path: Path, content: bytes):
    """Publish immutable evidence atomically. A retry of the same bytes uses the same path."""
    if path.is_file() and path.read_bytes() == content:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp_path = Path(tmp.name)
    try:
        tmp_path.write_bytes(content)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def matches_scope(row, actor, room):
    if row is None:
        return False
    if room:
        return row.location.kind == LocationKind.ROOM and row.location.room_id == room
    return row.location.kind == LocationKind.PERSONAL and row.owner_id == actor


def save(actor_id: str, room_id: str | None, draft: Draft) -> str:
    if demo.store_mode != "team":
        raise RuntimeError("초안을 저장하려면 팀 저장 도구를 연결해야 합니다.")
    if not isinstance(draft, Draft) or draft.actor_id != actor_id or (draft.room_id or PRIVATE) != (room_id or PRIVATE):
        raise PermissionError(DENIED)
    scope = demo.validate_room(actor_id, room_id)
    room = None if scope == PRIVATE else scope
    if not draft.content or draft.suffix not in SUFFIXES:
        raise ValueError("원본 문서를 확인할 수 없습니다.")
    digest = sha256(draft.content).hexdigest()
    source_path = UPLOADS / (digest + draft.suffix)
    candidate = draft.reservation.model_copy(deep=True)
    # Extraction never chooses the acting user or publication destination.
    candidate.owner_id = actor_id
    candidate.location = ManagedLocation(kind=LocationKind.ROOM if room else LocationKind.PERSONAL, room_id=room)
    candidate.source.ref = source_path.as_posix()
    candidate.dedupe_key = dedupe.reservation_key(candidate.external_ref, candidate.source.ref, digest)
    context = dict(actor_id=actor_id, room_id=room)

    with demo.lock:
        check = demo.call_store("check_duplicate", CheckDuplicateIn(**context, reservation=candidate))
        demo.log_result(actor_id, room, ExecutionRecord(tool="check_duplicate", actor_id=actor_id,
                        input_summary="예약 초안 중복 확인", ok=True, after={"status": check.status.value}))
        if check.status in (DuplicateStatus.CONFLICT, DuplicateStatus.UPDATE):
            raise ValueError("기존 자료와 차이가 있습니다. 어떤 자료가 유효한지 확인해야 합니다.")
        if check.status == DuplicateStatus.DUPLICATE:
            prior = demo.call_store("get_reservation", ReservationIdIn(
                **context, reservation_id=check.existing_reservation_id or candidate.id)).reservation
            if not matches_scope(prior, actor_id, room):
                raise PermissionError(DENIED)
            if prior.source.ref == candidate.source.ref:
                _retain(ROOT / source_path, draft.content)
            return "같은 예약이 이미 등록되어 있습니다. 기존 기록을 유지했습니다."

        # A committed DB row must never point at a vanished extractor temp file.
        # A timeout can follow a successful commit. Retain the content-addressed file for retry.
        _retain(ROOT / source_path, draft.content)
        saved = demo.call_store("save_reservation", SaveReservationIn(
            **context, reservation=candidate, expected_version=0))
        row = saved.reservation
        if (not matches_scope(row, actor_id, room) or
                (not saved.deduplicated and (row.source.ref != candidate.source.ref or
                                             row.owner_id != actor_id))):
            raise RuntimeError("저장 결과의 위치와 원본을 확인할 수 없습니다.")
        demo.log_result(actor_id, room, ExecutionRecord(tool="save_reservation", actor_id=actor_id,
                        input_summary="사용자가 확인한 예약 초안 저장", ok=True,
                        after={"reservation_id": row.id, "deduplicated": saved.deduplicated},
                        sources=[row.source]))
        return "이미 같은 예약이 등록되어 있습니다." if saved.deduplicated else f"‘{row.name}’ 예약을 저장했습니다."
