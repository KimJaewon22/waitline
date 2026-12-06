"""예약 초안 보관·보완 (4.1(3)): 누락이 있는 초안을 버리지 않고 보관 → 사용자 답으로 채움 → 규정 재검증 → 최초 저장.

도구: complete_draft, list_drafts, discard_draft (HANDLERS 는 store/tools.py 에서 함께 등록).
저장(save_reservation(draft_id=...))은 store/tools.py 가 이 모듈의 load/delete 를 쓴다.

규칙
- 초안은 소유자(actor_id)만 보고 고칠 수 있다. 남의 초안과 없는 초안은 같은 PERMISSION_DENIED 로 답한다 (존재 여부 비노출, T26).
- 초안은 conversation_id 로 묶인다. list_drafts 는 같은 사용자·같은 conversation_id 의 초안만 보여 준다
  (conversation_id 가 없으면 conversation_id 없이 만든 초안끼리만).
- ready_to_save = missing_fields 와 needs_confirmation 이 모두 빈 경우.

complete_draft 의 answers 키
- 단순 필드: name, vendor, use_date, use_end_date, use_time, party_size, amount_krw, min_participants,
  arrival_deadline, external_ref
- policy.cancel                      : 구간 목록 전체 교체 [{"deadline": ..., "fee_krw": 0}, ...]
- policy.cancel.free_deadline        : 무료 취소 기한 (수수료 0 구간을 넣거나 바꾼다)
- policy.cancel[i].deadline|fee_krw|fee_percent|note : i 번째 구간 수정. i 가 구간 수와 같으면 새 구간 (수수료 필수)
- policy.add_person                  : {"guaranteed_until", "extra_fee_krw", ...} 전체
- policy.add_person.guaranteed_until | extra_fee_krw | requires_availability | max_extra_persons
사용자 답으로 채운 취소 구간의 FeeTier.source 는 SourceKind.USER_ANSWER (evidence 원문).
"""
from __future__ import annotations

import json
import re
import sqlite3
import uuid
from datetime import datetime, time
from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from contracts import clock
from contracts.clock import KST
from contracts.execution_log import ExecutionRecord
from contracts.models import Reservation, Source, SourceKind
from contracts.tool_specs import (CompleteDraftIn, DiscardDraftIn, DraftListOut, DraftOut,
                                  DraftSummary, ErrorCode, ListDraftsIn)

from . import db

_SCHEMA = """
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, room_id TEXT, conversation_id TEXT,
    payload TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS saved_drafts (
    draft_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, reservation_id TEXT NOT NULL
);
"""
SCALAR_FIELDS = {"name", "vendor", "use_date", "use_end_date", "use_time", "party_size", "amount_krw",
                 "min_participants", "arrival_deadline", "external_ref"}
_NOTE_LINE = re.compile(r"^\[확인 필요\] ([A-Za-z_][\w.]*):")  # extract 가 붙이는 '[확인 필요] 필드: 사유'
_TIER_KEY = re.compile(r"^policy\.cancel\[(\d+)\]\.(deadline|fee_krw|fee_percent|note)$")
_ADD_SUB = {"guaranteed_until", "extra_fee_krw", "requires_availability", "max_extra_persons"}


class Draft:
    def __init__(self, draft_id, actor_id, room_id, conversation_id, reservation, missing, needs, text_origin, created_at):
        self.draft_id, self.actor_id, self.room_id, self.conversation_id = draft_id, actor_id, room_id, conversation_id
        self.reservation: Reservation = reservation
        self.missing: List[str] = missing
        self.needs: List[str] = needs
        self.text_origin: str = text_origin
        self.created_at: datetime = created_at

    @property
    def ready(self) -> bool:
        return not self.missing and not self.needs


def ensure_schema(conn) -> None:
    conn.executescript(_SCHEMA)


def confirmation_targets(res: Reservation) -> List[str]:
    """모델이 옮긴 글에서 읽은 값 중 사용자 확인이 필요한 항목 (기한·금액)."""
    out = []
    if res.amount_krw is not None:
        out.append("amount_krw")
    if res.arrival_deadline is not None:
        out.append("arrival_deadline")
    if res.policy.cancel:
        out.append("policy.cancel")
    if res.policy.add_person is not None:
        out.append("policy.add_person")
    return out


def _dump(res, missing, needs, text_origin) -> str:
    return json.dumps({"reservation": json.loads(res.model_dump_json()), "missing": missing,
                       "needs": needs, "text_origin": text_origin}, ensure_ascii=False)


def create(actor_id: str, room_id: Optional[str], conversation_id: Optional[str], res: Reservation,
           missing: List[str], needs: List[str], text_origin: str) -> str:
    draft_id = "DRF-" + uuid.uuid4().hex[:12]
    with db.connect() as conn:
        ensure_schema(conn)
        conn.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?)",
                     (draft_id, actor_id, room_id, conversation_id, _dump(res, missing, needs, text_origin),
                      clock.now().isoformat()))
    return draft_id


def _row_to_draft(row) -> Draft:
    data = json.loads(row["payload"])
    return Draft(row["draft_id"], row["actor_id"], row["room_id"], row["conversation_id"],
                 Reservation.model_validate(data["reservation"]), data["missing"], data["needs"],
                 data["text_origin"], datetime.fromisoformat(row["created_at"]))


def load(conn, draft_id: str, actor_id: str) -> Optional[Draft]:
    """소유자의 초안만. 없는 초안과 남의 초안은 구분하지 않는다 (None)."""
    ensure_schema(conn)
    row = conn.execute("SELECT * FROM drafts WHERE draft_id=?", (draft_id,)).fetchone()
    if row is None or row["actor_id"] != actor_id:
        return None
    return _row_to_draft(row)


def delete(conn, draft_id: str) -> None:
    conn.execute("DELETE FROM drafts WHERE draft_id=?", (draft_id,))


def mark_saved(conn, draft_id: str, actor_id: str, reservation_id: str) -> None:
    """초안을 예약으로 저장한 기록. 같은 초안을 다시 저장하면 이 기록으로 기존 예약을 돌려준다."""
    ensure_schema(conn)
    conn.execute("INSERT OR REPLACE INTO saved_drafts VALUES (?,?,?)", (draft_id, actor_id, reservation_id))


def saved_reservation_id(conn, draft_id: str, actor_id: str) -> Optional[str]:
    """이미 저장된 '내' 초안이면 예약 id. 없는 초안·남의 초안은 구분하지 않는다 (None)."""
    ensure_schema(conn)
    row = conn.execute("SELECT actor_id, reservation_id FROM saved_drafts WHERE draft_id=?", (draft_id,)).fetchone()
    if row is None or row["actor_id"] != actor_id:
        return None
    return row["reservation_id"]


def _record(tool, actor, ok, error=None, after=None, sources=None):
    return ExecutionRecord(tool=tool, actor_id=actor, input_summary=tool, ok=ok, error=error, after=after,
                           sources=sources or [])


def _fail(tool, actor, code: ErrorCode, message: Optional[str] = None, out=DraftOut):
    msg = message or code.value
    return out(ok=False, error=msg, error_code=code, record=_record(tool, actor, False, error=msg))


def _out(tool, d: Draft, args, note: Optional[Dict[str, Any]] = None) -> DraftOut:
    return DraftOut(draft_id=d.draft_id, reservation_draft=d.reservation, missing_fields=d.missing,
                    needs_confirmation=d.needs, ready_to_save=d.ready,
                    record=_record(tool, args.actor_id, True, sources=[d.reservation.source],
                                   after={"draft_id": d.draft_id, "missing_fields": d.missing,
                                          "needs_confirmation": d.needs, "ready_to_save": d.ready, **(note or {})}))


def _same_context(d: Draft, args) -> bool:
    cid = getattr(args, "conversation_id", None)
    return cid is None or cid == d.conversation_id


# ---------- 답으로 채우기 ----------
class AnswerError(ValueError):
    pass


def _effective_fee(t, amount: Optional[int]) -> Optional[float]:
    if t.fee_krw is not None:
        return float(t.fee_krw)
    return amount * t.fee_percent / 100 if amount is not None else None


def _apply(d: Draft, answers: Dict[str, Any], evidence: str) -> Tuple[Reservation, set]:
    """답을 반영한 새 Reservation 과 '답이 건드린 필드' 집합."""
    data = json.loads(d.reservation.model_dump_json())
    touched: set = set()
    user_src = Source(kind=SourceKind.USER_ANSWER, ref=f"draft:{d.draft_id}", evidence=evidence)
    src_json = json.loads(user_src.model_dump_json())
    cancel: List[Dict[str, Any]] = data["policy"]["cancel"]
    tier_edits: Dict[int, Dict[str, Any]] = {}
    add: Dict[str, Any] = dict(data["policy"]["add_person"] or {})
    add_touched = False

    for key, value in answers.items():
        if key in SCALAR_FIELDS:
            data[key] = value
            touched.add(key)
        elif key == "policy.cancel":
            if not isinstance(value, list):
                raise AnswerError("policy.cancel 은 구간 목록이어야 합니다.")
            cancel = [dict(t, source=src_json) for t in value]
            tier_edits.clear()
            touched.add("policy.cancel")
        elif key == "policy.cancel.free_deadline":
            cancel = [t for t in cancel if t.get("fee_krw") != 0]
            cancel.append({"deadline": value, "fee_krw": 0, "note": "무료 취소", "source": src_json})
            touched.add("policy.cancel.free_deadline")
        elif (m := _TIER_KEY.match(key)):
            tier_edits.setdefault(int(m[1]), {})[m[2]] = value
        elif key == "policy.add_person":
            if not isinstance(value, dict):
                raise AnswerError("policy.add_person 은 {guaranteed_until, extra_fee_krw} 형태여야 합니다.")
            add, add_touched = dict(value), True
            touched.add("policy.add_person")
        elif key.startswith("policy.add_person.") and key.split(".", 2)[2] in _ADD_SUB:
            add[key.split(".", 2)[2]] = value
            add_touched = True
            touched.add("policy.add_person.sub")
        else:
            raise AnswerError(f"알 수 없는 항목입니다: {key}")

    for i in sorted(tier_edits):
        edit = tier_edits[i]
        if i > len(cancel):
            raise AnswerError(f"policy.cancel[{i}] 는 현재 구간 수({len(cancel)})보다 뒤라 만들 수 없습니다.")
        if i == len(cancel):
            if "deadline" not in edit or ("fee_krw" not in edit and "fee_percent" not in edit):
                raise AnswerError(f"새 구간 policy.cancel[{i}] 에는 deadline 과 수수료(fee_krw 또는 fee_percent)가 모두 필요합니다.")
            cancel.append({})
        t = cancel[i]
        if "fee_krw" in edit:
            t["fee_percent"] = None  # 수수료는 정액·비율 중 하나만
        if "fee_percent" in edit:
            t["fee_krw"] = None
        t.update(edit)
        t["source"] = src_json
        touched.add("policy.cancel.tier")

    if touched & {"policy.cancel", "policy.cancel.free_deadline", "policy.cancel.tier"}:
        data["policy"]["cancel"] = cancel
        data["policy"]["registered"] = True
    if add_touched:
        if "guaranteed_until" in add and "extra_fee_krw" in add:
            data["policy"]["add_person"] = add
            data["policy"]["add_person_registered"] = True
        elif "policy.add_person" in touched:
            raise AnswerError("policy.add_person 에는 guaranteed_until 과 extra_fee_krw 가 모두 필요합니다.")
        # 일부만 답했으면 규정은 아직 채워지지 않은 것으로 둔다 (missing 유지)
    try:
        res = Reservation.model_validate(data)
    except ValidationError as e:
        loc = ".".join(str(x) for x in e.errors()[0]["loc"])
        raise AnswerError(f"답변 값이 예약 형식에 맞지 않습니다 ({loc}): {e.errors()[0]['msg']}") from e
    res.policy.cancel.sort(key=lambda t: t.deadline)
    return res, touched


def _check_consistency(res: Reservation) -> None:
    """채운 뒤 규정 재검증: 기한 순서, 이용일 이전, 중복 기한."""
    start = datetime.combine(res.use_date, res.use_time or time(23, 59, 59), tzinfo=KST)
    tiers = res.policy.cancel
    deadlines = [t.deadline for t in tiers]
    if len(set(deadlines)) != len(deadlines):
        raise AnswerError("같은 기한의 취소 구간이 두 개 이상입니다.")
    for t in tiers:
        if t.deadline > start:
            raise AnswerError(f"취소 기한 {t.deadline:%Y-%m-%d %H:%M} 이 이용일({res.use_date}) 이후입니다. 기한을 다시 확인해 주세요.")
    prev = None
    for t in tiers:  # 기한이 늦을수록 수수료는 같거나 커야 한다 (무료 → 일부 → 전액)
        fee = _effective_fee(t, res.amount_krw)
        if fee is not None and prev is not None and fee < prev:
            raise AnswerError("기한이 늦은 구간의 수수료가 더 낮습니다. 기한 순서와 수수료를 다시 확인해 주세요.")
        prev = fee if fee is not None else prev
    add = res.policy.add_person
    if add is not None and add.guaranteed_until > start:
        raise AnswerError("인원 추가 보장 기한이 이용일 이후입니다.")
    if res.use_end_date is not None and res.use_end_date < res.use_date:
        raise AnswerError("종료일이 이용일보다 앞섭니다.")


def _prune_resolved_notes(res: Reservation, missing: List[str], needs: List[str]) -> Reservation:
    """보완으로 해결된 항목의 '[확인 필요] <필드>: 사유' 줄을 근거에서 지운다. 필드명이 없는 줄은 둔다."""
    open_fields = list(missing) + list(needs)
    lines = res.source.evidence.split("\n")
    kept = []
    for ln in lines:
        m = _NOTE_LINE.match(ln)
        if m and not any(f == m[1] or f.startswith(m[1] + ".") for f in open_fields):
            continue
        kept.append(ln)
    if len(kept) == len(lines):
        return res
    return res.model_copy(update={"source": res.source.model_copy(update={"evidence": "\n".join(kept)})})


def _recompute_missing(d: Draft, res: Reservation, touched: set, answers: Dict[str, Any]) -> List[str]:
    missing = list(d.missing)
    for key in answers:
        if key in SCALAR_FIELDS and key in missing:
            missing.remove(key)
    if touched & {"policy.cancel", "policy.cancel.free_deadline", "policy.cancel.tier"} and res.policy.cancel:
        missing = [m for m in missing if not m.startswith("policy.cancel")]
    if res.policy.add_person is not None:
        missing = [m for m in missing if not m.startswith("policy.add_person")]
    return missing


# ---------- 도구 ----------
def complete_draft(args: CompleteDraftIn) -> DraftOut:
    tool = "complete_draft"
    try:
        with db.connect() as conn:
            d = load(conn, args.draft_id, args.actor_id)
            if d is None or not _same_context(d, args) or (args.room_id != d.room_id):
                return _fail(tool, args.actor_id, ErrorCode.PERMISSION_DENIED)
            if not args.evidence.strip():
                return _fail(tool, args.actor_id, ErrorCode.INVALID_INPUT, "사용자 답변 원문(evidence)이 필요합니다.")
            try:
                res, touched = _apply(d, args.answers, args.evidence)
                _check_consistency(res)
            except AnswerError as e:
                return _fail(tool, args.actor_id, ErrorCode.INVALID_INPUT, str(e))
            missing = _recompute_missing(d, res, touched, args.answers)
            needs = [n for n in d.needs if n not in args.confirm_fields and n not in args.answers]
            if "policy.cancel" in needs and not res.policy.cancel:
                needs.remove("policy.cancel")
            res = _prune_resolved_notes(res, missing, needs)
            d.reservation, d.missing, d.needs = res, missing, needs
            conn.execute("UPDATE drafts SET payload=? WHERE draft_id=?",
                         (_dump(res, missing, needs, d.text_origin), d.draft_id))
        return _out(tool, d, args, {"answered": sorted(args.answers), "confirmed": sorted(args.confirm_fields)})
    except sqlite3.Error:
        return _fail(tool, args.actor_id, ErrorCode.TOOL_FAILURE)


def list_drafts(args: ListDraftsIn) -> DraftListOut:
    tool = "list_drafts"
    try:
        with db.connect() as conn:
            ensure_schema(conn)
            if args.conversation_id is None:
                rows = conn.execute("SELECT * FROM drafts WHERE actor_id=? AND conversation_id IS NULL "
                                    "ORDER BY created_at, draft_id", (args.actor_id,)).fetchall()
            else:
                rows = conn.execute("SELECT * FROM drafts WHERE actor_id=? AND conversation_id=? "
                                    "ORDER BY created_at, draft_id", (args.actor_id, args.conversation_id)).fetchall()
        items = [_row_to_draft(r) for r in rows]
        return DraftListOut(drafts=[DraftSummary(draft_id=x.draft_id, name=x.reservation.name,
                                                 missing_fields=x.missing, created_at=x.created_at) for x in items],
                            record=_record(tool, args.actor_id, True, after={"count": len(items)}))
    except sqlite3.Error:
        return _fail(tool, args.actor_id, ErrorCode.TOOL_FAILURE, out=DraftListOut)


def discard_draft(args: DiscardDraftIn) -> DraftOut:
    tool = "discard_draft"
    try:
        with db.connect() as conn:
            d = load(conn, args.draft_id, args.actor_id)
            if d is None:
                return _fail(tool, args.actor_id, ErrorCode.PERMISSION_DENIED)
            delete(conn, d.draft_id)
        return DraftOut(draft_id=d.draft_id, missing_fields=d.missing, needs_confirmation=d.needs,
                        record=_record(tool, args.actor_id, True,
                                       after={"discarded": d.draft_id, "reason": args.reason}))
    except sqlite3.Error:
        return _fail(tool, args.actor_id, ErrorCode.TOOL_FAILURE)
