"""extract 도구 묶음 (담당: 팀원1 김건). 시그니처는 contracts/tool_specs.py 를 따른다.

extract_reservation : 확인서 파일 → 예약 초안 + 근거 + 빠진 필드
parse_event         : 모의 예약 이벤트·변경 통지 → 예약 초안

이 도구는 '초안'만 만든다. 중복·충돌 판정(check_duplicate)과 저장(save_reservation)은 store,
기한 계산은 calc 가 한다. 에이전트는 missing_fields 가 비어 있지 않으면 저장 전에 사용자에게 묻는다.

결과 규칙
- ok=False : 초안을 만들 수 없음 (파일 문제, 이용일 없음 등). 성공으로 표시하지 않는다 (T03).
- ok=True + missing_fields : 초안은 있으나 확인이 필요한 값이 있음. 해당 값은 비워 두고 추측하지 않는다.
- 취소 규정이 하나라도 불완전하면 policy.registered=False (계산 엔진이 '무료 취소 없음'으로 오해하지 않게).
  이미 읽은 구간은 버리지 않고 남겨 둔다 → 사용자가 빠진 값만 정정하면 된다.
"""
from __future__ import annotations

import hashlib
import sqlite3
from typing import Any, Dict, List, Optional

from pydantic import ValidationError

from contracts import seed
from contracts.dedupe import reservation_key
from contracts.execution_log import ExecutionRecord
from contracts.models import (AddPersonRule, FeeTier, LocationKind,
                              ManagedLocation, Policy, Reservation, Source,
                              SourceKind)
from contracts.tool_specs import ErrorCode, ExtractIn, ExtractOut, ParseEventIn

from mcp_server.store import drafts

from .parser import parse_text
from .reader import Document, ReadError, load_document
from .vision import install_from_env

# 환경 변수(EXTRACT_VISION_PROVIDER·EXTRACT_VISION_MODEL·LLM_API_KEY)가 갖춰졌을 때만 이미지 판독기를 연결한다
install_from_env()

TIER_SOURCE_REF = "confirmation"  # 구간 출처의 고정 ref
UNNAMED = "이름 미확인 예약"  # 예약명은 필수 필드라 비울 수 없다. missing_fields 에 'name' 이 함께 남는다.
FIELD_ORDER = ["name", "use_date", "party_size", "amount_krw", "policy.cancel",
               "policy.add_person", "policy.add_person.guaranteed_until",
               "policy.add_person.extra_fee_krw", "external_ref", "vendor", "min_participants",
               "arrival_deadline"]


def _location(args) -> ManagedLocation:
    if args.room_id:
        return ManagedLocation(kind=LocationKind.ROOM, room_id=args.room_id)
    return ManagedLocation(kind=LocationKind.PERSONAL)


def _sorted_missing(names: List[str]) -> List[str]:
    order = {n: i for i, n in enumerate(FIELD_ORDER)}
    return sorted(dict.fromkeys(names), key=lambda n: (order.get(n, 99), n))


def _evidence_text(evidence: Dict[str, str], notes: List[str]) -> str:
    """'[필드] 원문' 줄 묶음. (계약상 예약당 근거가 하나라 필드명을 붙여 합친다)"""
    lines = [f"[{k}] {v}" for k, v in evidence.items()]
    lines += [f"[확인 필요] {n}" for n in notes]
    return "\n".join(lines)


def _fail(tool: str, args, code: ErrorCode, message: str, missing: Optional[List[str]] = None) -> ExtractOut:
    record = ExecutionRecord(tool=tool, input_summary=_summary(tool, args), ok=False,
                             error=message, actor_id=args.actor_id)
    return ExtractOut(ok=False, error=message, error_code=code,
                      missing_fields=missing or [], record=record)


def _summary(tool: str, args) -> str:
    if tool == "extract_reservation":
        return f"file={args.file_path or 'text'} room={args.room_id or 'personal'}"
    return f"event={args.event_id} room={args.room_id or 'personal'}"


def _draft_id(key: str) -> str:
    return "DRAFT-" + key.split(":", 1)[1][:10]


# ---------- extract_reservation ----------
def extract_reservation(args: ExtractIn) -> ExtractOut:
    """이미지/PDF/텍스트에서 예약 초안과 근거 추출  (관련: T01, T02, T03, T04, T17)"""
    tool = "extract_reservation"
    from_text = args.file_path is None
    if from_text:
        # 채팅에 붙여 넣은 글(user_text) 또는 빌더 모델이 이미지에서 옮긴 글(model_transcription). 파일과 같은 규칙으로 판독한다.
        if not (args.text or "").strip():
            return _fail(tool, args, ErrorCode.INVALID_INPUT, "판독할 확인서 글이 비어 있습니다.")
        sha = hashlib.sha256(args.text.encode("utf-8")).hexdigest()
        kind = SourceKind.MODEL_TRANSCRIPTION if args.text_origin == "model_transcription" else SourceKind.TEXT
        doc = Document(text=args.text, kind=kind, sha256=sha)
        source_ref = f"text:{sha[:12]}"
    else:
        try:
            doc = load_document(args.file_path)
        except ReadError as e:
            return _fail(tool, args, ErrorCode(e.code), str(e))
        source_ref = args.file_path

    p = parse_text(doc.text)
    notes = list(p.notes)
    if doc.pages_without_text:
        notes.append(f"글자를 읽지 못한 쪽: {doc.pages_without_text} (해당 쪽의 조건은 직접 확인 필요)")

    found_anything = any(k in p.values for k in ("use_date", "amount_krw", "party_size")) or p.values.get("cancel")
    if not found_anything:
        return _fail(tool, args, ErrorCode.INVALID_INPUT,
                     "확인서에서 예약 정보를 찾지 못했습니다. 예약 확인서가 맞는지, 글자가 보이는지 확인해 주세요.",
                     _sorted_missing(p.missing))

    missing = _sorted_missing(p.missing)
    if "use_date" not in p.values:
        return _fail(tool, args, ErrorCode.MISSING_INFO,
                     "이용일을 확인할 수 없어 예약 초안을 만들지 못했습니다. 이용일을 알려 주세요.", missing)

    # 구간별 출처(결정 3): note 가 구간을 읽은 원문 줄이다. 쪽 번호는 판독기가 줄별로 주지 않아 None 으로 둔다.
    # FeeTier 는 중복 판정·같은 내용 비교에 쓰이므로 kind 는 PDF/TEXT 둘뿐이고 ref 는 고정값이다.
    # 파일 경로·글 해시 같은 원본 식별은 예약 전체 출처(Reservation.source)가 맡는다.
    tier_kind = SourceKind.PDF if doc.kind == SourceKind.PDF else SourceKind.TEXT
    cancel = [FeeTier(**({**t, "source": Source(kind=tier_kind, ref=TIER_SOURCE_REF, evidence=t["note"])}
                         if t.get("note") else t))
              for t in p.values["cancel"]]
    add = p.values.get("add_person")
    complete = p.values["policy_complete"] and not any(m.startswith("policy.cancel") for m in missing)
    # 인원 추가 규정이 있는 것 같은데 읽지 못했으면(missing) '불가'가 아니라 '미확인'으로 둔다
    add_unread = add is None and any(m.startswith("policy.add_person") for m in missing)
    policy = Policy(registered=complete, cancel=cancel, add_person_registered=not add_unread,
                    add_person=AddPersonRule(**add) if add else None)

    external_ref = p.values.get("external_ref")
    key = reservation_key(external_ref, source_ref, doc.sha256)
    page = 1 if doc.kind == SourceKind.PDF else None
    try:
        draft = Reservation(
            id=_draft_id(key),
            name=p.values.get("name") or UNNAMED,
            vendor=p.values.get("vendor"),
            location=_location(args),
            owner_id=args.actor_id,
            use_date=p.values["use_date"],
            use_end_date=p.values.get("use_end_date"),
            use_time=p.values.get("use_time"),
            use_end_time=p.values.get("use_end_time"),
            party_size=p.values.get("party_size"),
            amount_krw=p.values.get("amount_krw"),
            min_participants=p.values.get("min_participants"),
            arrival_deadline=p.values.get("arrival_deadline"),
            external_ref=external_ref,
            policy=policy,
            source=Source(kind=doc.kind, ref=source_ref, evidence=_evidence_text(p.evidence, notes), page=page),
            dedupe_key=key,
        )
    except ValidationError as e:
        return _fail(tool, args, ErrorCode.INVALID_INPUT, f"추출한 값이 예약 형식에 맞지 않습니다: {e.errors()[0]['msg']}", missing)

    stored_id: Optional[str] = None
    needs: List[str] = []
    if from_text:
        # 누락이 있어도 초안을 버리지 않고 보관한다 (보완 → 재검증 → 최초 저장). 모델 판독 값 중 기한·금액은 확인이 필요하다.
        if args.text_origin == "model_transcription":
            needs = drafts.confirmation_targets(draft)
        try:
            stored_id = drafts.create(args.actor_id, args.room_id, args.conversation_id, draft, missing, needs,
                                      args.text_origin)
        except sqlite3.Error:
            return _fail(tool, args, ErrorCode.TOOL_FAILURE, "초안을 보관하지 못했습니다. 다시 시도해 주세요.", missing)

    record = ExecutionRecord(tool=tool, input_summary=_summary(tool, args), ok=True,
                             after={"draft_id": draft.id, "missing_fields": missing, "stored_draft_id": stored_id,
                                    "needs_confirmation": needs,
                                    "policy_registered": policy.registered, "content_sha256": doc.sha256},
                             sources=[draft.source], actor_id=args.actor_id)
    return ExtractOut(ok=True, reservation_draft=draft, missing_fields=missing, draft_id=stored_id,
                      needs_confirmation=needs, record=record)


# ---------- parse_event ----------
_EVENT_FIELDS = {"name", "vendor", "use_date", "use_end_date", "use_time", "use_end_time", "party_size", "amount_krw",
                 "min_participants", "arrival_deadline", "external_ref"}


def _mock_catalog() -> Dict[str, Dict[str, Any]]:
    """모의 연동 업체가 갖고 있는 예약 상세 (예약번호 → 필드).

    시나리오의 수신 이벤트(seed.EVENTS)는 예약번호만 담고, 이름·이용일 같은 상세는 연동 업체 쪽에 있다.
    실제 업체 연결이 없으므로 시연용 상세는 seed.R06_AFTER_IMPORT 를 업체 응답으로 삼는다.
    simulated=True 인 이벤트에만 쓴다 (실제 연동 이벤트를 가짜 값으로 채우지 않기 위해).
    """
    r = seed.R06_AFTER_IMPORT
    detail = {k: getattr(r, k) for k in _EVENT_FIELDS if getattr(r, k) is not None}
    return {r.external_ref: detail}


def parse_event(args: ParseEventIn) -> ExtractOut:
    """예약 이벤트·변경 통지를 예약 초안으로 해석  (관련: T05, T06, T17)

    payload 예 (모의 연동): {"external_ref": "SIM-CAR-006", "name": "제주 렌터카",
      "use_date": "2026-12-20", "use_end_date": "2026-12-22", "target_user_id": "u_user",
      "source": "연동 시뮬레이션", "simulated": true,
      "policy": {"cancel": [{"deadline": "...", "fee_krw": 0}], "add_person": {...}}}
    자동 수신 예약은 저장 위치 선택 전까지 UNASSIGNED (개인에게만 보임). 규정이 없으면 registered=False.
    """
    tool = "parse_event"
    payload: Dict[str, Any] = dict(args.payload or {})
    missing: List[str] = []

    fields = {k: payload[k] for k in _EVENT_FIELDS if payload.get(k) not in (None, "")}
    from_catalog: List[str] = []
    if payload.get("simulated") is True and fields.get("external_ref") in _mock_catalog():
        for k, v in _mock_catalog()[fields["external_ref"]].items():
            if k not in fields:
                fields[k] = v
                from_catalog.append(k)
    if "name" not in fields:
        missing.append("name")
    if "use_date" not in fields:
        missing.append("use_date")
        return _fail(tool, args, ErrorCode.MISSING_INFO, "이벤트에 이용일이 없어 예약 초안을 만들지 못했습니다.", missing)

    raw_policy = payload.get("policy") or {}
    cancel_raw = raw_policy.get("cancel") or []
    if not cancel_raw:
        missing.append("policy.cancel")
    simulated = payload.get("simulated")
    if not isinstance(simulated, bool):
        simulated = True  # 현재 연결된 실제 예약 서비스가 없으므로 출처를 모르면 시뮬레이션으로 표시

    external_ref = fields.get("external_ref")
    key = reservation_key(external_ref, f"event:{args.event_id}")
    try:
        draft = Reservation(
            id=payload.get("reservation_id") or _draft_id(key),
            name=fields.get("name") or UNNAMED,
            location=ManagedLocation(kind=LocationKind.UNASSIGNED),
            owner_id=payload.get("target_user_id") or args.actor_id,
            policy=Policy(registered=bool(cancel_raw),
                          cancel=[FeeTier(**t) for t in cancel_raw],
                          change=[FeeTier(**t) for t in raw_policy.get("change") or []],
                          add_person=AddPersonRule(**raw_policy["add_person"]) if raw_policy.get("add_person") else None,
                          add_person_registered=raw_policy.get("add_person_registered", True),
                          rate_class=raw_policy.get("rate_class")),
            source=Source(kind=SourceKind.EVENT, ref=args.event_id,
                          evidence=str(payload.get("source") or ("연동 시뮬레이션" if simulated else "외부 연동")),
                          simulated=simulated),
            dedupe_key=key,
            **{k: v for k, v in fields.items() if k != "name"},
        )
    except (ValidationError, TypeError) as e:
        msg = e.errors()[0]["msg"] if isinstance(e, ValidationError) else str(e)
        return _fail(tool, args, ErrorCode.INVALID_INPUT, f"이벤트 내용이 예약 형식에 맞지 않습니다: {msg}", missing)

    missing = _sorted_missing(missing)
    record = ExecutionRecord(tool=tool, input_summary=_summary(tool, args), ok=True,
                             after={"draft_id": draft.id, "missing_fields": missing,
                                    "policy_registered": draft.policy.registered,
                                    "filled_from_mock_provider": sorted(from_catalog)},
                             sources=[draft.source], actor_id=args.actor_id)
    return ExtractOut(ok=True, reservation_draft=draft, missing_fields=missing, record=record)


HANDLERS = {
    "extract_reservation": extract_reservation,
    "parse_event": parse_event,
}
