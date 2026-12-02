"""T01~T04·T17: 예약 자료 분석(extract) → 팀 저장 도구(store) → 계산(calc) 까지 실제 도구로 잇는 시나리오.

이미지 판독은 외부 API 를 부르지 않는다. testdata/R01 의 PNG 를 사람이 옮겨 적은 전사본
(tests/extract_samples/png_*.txt, 가려진 곳은 [가려짐])을 돌려주는 가짜 판독기를 끼워, 판독 결과가 같을 때
그 뒤 처리가 정답과 맞는지 확인한다.
"""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest

from contracts import seed
from contracts.clock import KST
from contracts.models import LocationKind, Source, SourceKind
from contracts.tool_specs import (CheckDuplicateIn, CorrectReservationIn, DuplicateStatus, ErrorCode,
                                  ExtractIn, LastWaitIn, ListReservationsIn, MoveLocationIn,
                                  ReservationIdIn, SaveReservationIn)
from mcp_server.calc.tools import calc_last_wait
from mcp_server.extract import reader
from mcp_server.extract.tools import extract_reservation
from mcp_server.store import db, tools

ROOT = Path(__file__).resolve().parents[2]
TESTDATA = ROOT / "testdata"
SAMPLES = ROOT / "tests" / "extract_samples"
COMPARED = ["name", "use_date", "use_end_date", "use_time", "party_size", "amount_krw",
            "min_participants", "arrival_deadline"]


def _dt(month, day, hour, minute=0):
    return datetime(2026, month, day, hour, minute, tzinfo=KST)


@pytest.fixture
def extract_env(store_env, tmp_path, monkeypatch):
    """팀 DB(seed) + 판독 캐시 격리 + 고정 전사본 판독기."""
    monkeypatch.setenv("EXTRACT_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", os.pathsep.join([str(ROOT), str(tmp_path)]))

    def fixed_transcriber(data: bytes, mime: str) -> str:
        for png in (TESTDATA / "R01").glob("*.png"):
            if png.read_bytes() == data:
                return (SAMPLES / f"png_{png.stem}.txt").read_text(encoding="utf-8")
        return ""  # 모르는 이미지 = 읽지 못함

    reader.set_transcriber(fixed_transcriber, "fixed-transcript")
    try:
        yield store_env
    finally:
        reader.set_transcriber(None)


def _forget(rid):
    """시나리오 '미등록' 상태: seed 에 미리 들어 있는 예약을 지운다."""
    with db.connect() as conn:
        conn.execute("DELETE FROM reservation_history WHERE reservation_id=?", (rid,))
        conn.execute("DELETE FROM reservations WHERE id=?", (rid,))


def _extract(actor, path, room=None):
    return extract_reservation(ExtractIn(actor_id=actor, room_id=room, file_path=str(path)))


def _save(actor, draft, room=None):
    return tools.save_reservation(SaveReservationIn(actor_id=actor, room_id=room, reservation=draft))


def _ids(actor, room=None):
    return {r.id for r in tools.list_reservations(ListReservationsIn(actor_id=actor, room_id=room)).reservations}


def _tiers(r):
    return [(t.deadline, t.fee_krw) for t in r.policy.cancel]


def _same_as_seed(draft, expected):
    for field in COMPARED:
        assert getattr(draft, field) == getattr(expected, field), field
    assert _tiers(draft) == _tiers(expected)
    assert draft.policy.add_person == expected.policy.add_person
    assert draft.policy.registered == expected.policy.registered


def _add_person_wait(actor, rid, room=None):
    out = calc_last_wait(LastWaitIn(actor_id=actor, room_id=room, reservation_id=rid))
    assert out.ok, out.error
    return next(d for d in out.decisions if d.kind == "add_person")


def _register_r01(file_name="confirmation.png"):
    """T01 흐름: 사용자 개인 채팅에 R01 확인서를 올려 개인 예약으로 저장."""
    _forget("R01")
    ex = _extract(seed.USER, TESTDATA / "R01" / file_name)
    assert ex.ok and ex.missing_fields == [], ex.missing_fields
    saved = _save(seed.USER, ex.reservation_draft)
    assert saved.ok and not saved.deduplicated
    return saved.reservation


# ---------- T01 개인 예약 등록 ----------
@pytest.mark.parametrize("file_name", ["confirmation.png", "confirmation.txt"])
def case_T01(extract_env, file_name):
    """이미지와 텍스트 각각 (별도 초기화) 같은 결과."""
    r = _register_r01(file_name)
    _same_as_seed(r, seed.R01)
    assert r.location.kind == LocationKind.PERSONAL and r.owner_id == seed.USER
    # 근거: 확인서 원문 줄이 남는다
    assert r.source.kind == (SourceKind.IMAGE if file_name.endswith(".png") else SourceKind.MANUAL)
    assert "무료 취소" in r.source.evidence and "240,000" in r.source.evidence
    # 다른 사용자에게 보이지 않는다
    assert r.id in _ids(seed.USER)
    assert r.id not in _ids(seed.JISU) and r.id not in _ids(seed.JISU, "G01")
    assert not tools.get_reservation(ReservationIdIn(actor_id=seed.JISU, reservation_id=r.id)).ok


# ---------- T02 단체방 PDF 등록 ----------
def case_T02(extract_env):
    _forget("R02")
    ex = _extract(seed.JISU, TESTDATA / "R02" / "confirmation.pdf", room="G01")
    assert ex.ok, ex.error
    draft = ex.reservation_draft
    assert draft.location.kind == LocationKind.ROOM and draft.location.room_id == "G01"
    saved = _save(seed.JISU, draft, room="G01")
    assert saved.ok
    r = saved.reservation
    _same_as_seed(r, seed.R02)
    assert r.min_participants == 3 and r.source.kind == SourceKind.PDF
    # 방 멤버 모두 조회, 방 밖 사람은 조회 불가
    for member in (seed.USER, seed.JISU, seed.MINSU):
        assert r.id in _ids(member, "G01")
    assert r.id not in _ids(seed.MOM)


# ---------- T03 불명확한 자료 ----------
def case_T03(extract_env):
    _forget("R01")
    ex = _extract(seed.USER, TESTDATA / "R01" / "missing-free-cancellation-date.png")
    draft = ex.reservation_draft
    # 날짜를 추측하지 않는다: 무료 취소 구간을 만들지 않고 확인 항목으로 남긴다
    assert ex.ok and "policy.cancel" in ex.missing_fields
    assert draft.policy.registered is False
    assert all(t.fee_krw != 0 for t in draft.policy.cancel)
    assert "[확인 필요]" in draft.source.evidence
    # 확인된 값(인원·금액·인원 추가)은 그대로 쓴다
    assert (draft.party_size, draft.amount_krw) == (2, 240_000)
    assert draft.policy.add_person == seed.R01.policy.add_person

    saved = _save(seed.USER, draft)
    assert saved.ok
    # 사용자가 "12월 10일 18시 전까지야" 라고 답한다 → 출처를 사용자 입력으로 기록
    answer = Source(kind=SourceKind.MANUAL, ref="chat:user-answer",
                    evidence="사용자 답변: 무료 취소 12월 10일 18시 전까지")
    fixed = saved.reservation.policy.model_copy(update={"registered": True, "cancel": seed.R01.policy.cancel})
    corrected = tools.correct_reservation(CorrectReservationIn(
        actor_id=seed.USER, reservation_id=saved.reservation.id, changes={"policy": fixed}, source=answer))
    assert corrected.ok
    r = corrected.reservation
    assert r.source == answer and r.version == saved.reservation.version + 1
    assert _tiers(r) == _tiers(seed.R01)
    # 답변 후 계산: 처리 여유 30분 → 권장 시각 17:30
    out = calc_last_wait(LastWaitIn(actor_id=seed.USER, reservation_id=r.id))
    assert out.ok and out.deadline_at == _dt(12, 10, 18) and out.last_wait_at == _dt(12, 10, 17, 30)


def case_T03_unreadable_file_is_not_success(extract_env, tmp_path):
    blurry = tmp_path / "blurry.png"
    blurry.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)  # 판독기가 아무 글자도 못 읽는 이미지
    ex = extract_reservation(ExtractIn(actor_id=seed.USER, file_path=str(blurry)))
    assert ex.ok is False and ex.reservation_draft is None
    assert ex.error_code == ErrorCode.INVALID_INPUT and "읽지 못했습니다" in ex.error
    with db.connect() as conn:  # 아무것도 저장하지 않았다
        assert conn.execute("SELECT count(*) FROM reservations").fetchone()[0] == len(seed.RESERVATIONS)


# ---------- T04 중복·충돌 ----------
def case_T04(extract_env):
    first = _register_r01("confirmation.png")
    before = len(_ids(seed.USER))
    # 같은 자료를 한 번 더: 새로 만들지 않는다
    again = _extract(seed.USER, TESTDATA / "R01" / "confirmation.png")
    check = tools.check_duplicate(CheckDuplicateIn(actor_id=seed.USER, reservation=again.reservation_draft))
    assert check.status == DuplicateStatus.DUPLICATE and check.existing_reservation_id == first.id
    dup = _save(seed.USER, again.reservation_draft)
    assert dup.ok and dup.deduplicated and len(_ids(seed.USER)) == before
    # 같은 예약 번호인데 금액이 다른 자료: 덮어쓰지 않고 확인 요청
    other = _extract(seed.USER, TESTDATA / "R01" / "conflicting-amount.png")
    assert other.ok and other.reservation_draft.amount_krw == 250_000
    check = tools.check_duplicate(CheckDuplicateIn(actor_id=seed.USER, reservation=other.reservation_draft))
    assert check.status == DuplicateStatus.CONFLICT and check.conflicting_fields == ["amount_krw"]
    refused = _save(seed.USER, other.reservation_draft)
    assert not refused.ok and refused.error_code == ErrorCode.CONFLICT
    kept = tools.get_reservation(ReservationIdIn(actor_id=seed.USER, reservation_id=first.id)).reservation
    assert kept.amount_krw == 240_000 and len(_ids(seed.USER)) == before


# ---------- T17 변경 확인서 ----------
def case_T17(extract_env):
    r = _register_r01("confirmation.png")
    moved = tools.move_reservation(MoveLocationIn(actor_id=seed.USER, reservation_id=r.id, to_room_id="G01"))
    assert moved.ok
    assert _add_person_wait(seed.USER, r.id, "G01").last_wait_at == _dt(12, 11, 14, 30)
    count = len(_ids(seed.USER))

    upd = _extract(seed.USER, TESTDATA / "R01" / "updated-confirmation.txt", room="G01")
    assert upd.ok and upd.reservation_draft.policy.add_person.guaranteed_until == _dt(12, 11, 17)
    # 같은 예약 번호 → 같은 예약으로 찾고, 달라진 곳은 취소·인원 규정뿐
    check = tools.check_duplicate(CheckDuplicateIn(actor_id=seed.USER, room_id="G01",
                                                   reservation=upd.reservation_draft))
    assert check.existing_reservation_id == r.id and check.conflicting_fields == ["policy"]
    # 유효한 변경 확인서로 확인되면 기존 예약을 갱신한다 (새 예약을 만들지 않음)
    applied = tools.correct_reservation(CorrectReservationIn(
        actor_id=seed.USER, room_id="G01", reservation_id=r.id,
        changes={"policy": upd.reservation_draft.policy}, source=upd.reservation_draft.source))
    assert applied.ok and applied.reservation.version == moved.reservation.version + 1
    assert applied.reservation.source.ref.endswith("updated-confirmation.txt")
    assert len(_ids(seed.USER)) == count
    # 권장 시각 12/11 16:30 — 제주방과 개인 전체 현황에서 같다
    assert _add_person_wait(seed.USER, r.id, "G01").last_wait_at == _dt(12, 11, 16, 30)
    assert _add_person_wait(seed.USER, r.id).last_wait_at == _dt(12, 11, 16, 30)
    assert _add_person_wait(seed.JISU, r.id, "G01").last_wait_at == _dt(12, 11, 16, 30)
    # 이력: 생성 → 이동 → 정정, 이전 확인서 근거가 이력에 남는다
    history = tools.reservation_history(seed.USER, r.id, "G01")
    assert [h["action"] for h in history][-1] == "corrected"
    assert "confirmation.png" in history[-1]["before_payload"]
