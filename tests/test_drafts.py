"""초안 보완 흐름 (4.1(3)): 텍스트 판독 → 초안 보관 → 답으로 보완 → 규정 재검증 → 최초 저장 → 방으로 이동."""
from __future__ import annotations

from pathlib import Path

import pytest

from contracts import clock, seed
from contracts.models import LocationKind, SourceKind
from contracts.tool_specs import (CompleteDraftIn, DiscardDraftIn, ErrorCode, ExtractIn, ListDraftsIn,
                                  ListReservationsIn, MoveLocationIn, ReservationIdIn, SaveReservationIn)
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.calc.tools import calc_impact
from mcp_server.extract.tools import extract_reservation
from mcp_server.server import all_handlers
from mcp_server.store import db, tools

SAMPLES = Path(__file__).parent / "extract_samples"
MISSING_TEXT = (SAMPLES / "png_missing-free-cancellation-date.txt").read_text(encoding="utf-8")
FULL_TEXT = (SAMPLES / "r01_stay.txt").read_text(encoding="utf-8")
FREE = "2026-12-10T18:00:00+09:00"
U = seed.USER


@pytest.fixture
def env(tmp_path):
    """4.1 시작 상태: R01 없음."""
    previous = get_data_source()
    db.init_db(str(tmp_path / "d.sqlite"))
    db.reset_to_seed()
    with db.connect() as conn:
        conn.execute("DELETE FROM reservations WHERE id='R01'")
    clock.set_now(seed.BASE_TIME)
    try:
        yield
    finally:
        set_data_source(previous)
        clock.reset()


def extract(text=MISSING_TEXT, actor=U, conv="c1", origin="user_text", room=None):
    return extract_reservation(ExtractIn(actor_id=actor, room_id=room, text=text, text_origin=origin,
                                         conversation_id=conv))


def complete(draft_id, answers, actor=U, evidence="무료 취소는 12월 10일 18시까지예요", confirm=(), conv=None, room=None):
    return tools.HANDLERS["complete_draft"](CompleteDraftIn(
        actor_id=actor, room_id=room, draft_id=draft_id, answers=answers, evidence=evidence,
        confirm_fields=list(confirm), conversation_id=conv))


def save(draft_id, actor=U, room=None):
    return tools.save_reservation(SaveReservationIn(actor_id=actor, room_id=room, draft_id=draft_id))


def listed(actor=U, conv="c1"):
    return tools.HANDLERS["list_drafts"](ListDraftsIn(actor_id=actor, conversation_id=conv)).drafts


def test_handlers_are_real_not_placeholders():
    h = all_handlers()
    for name in ("complete_draft", "list_drafts", "discard_draft"):
        assert h[name] is tools.HANDLERS[name]


def test_text_extract_normal_complete_text_is_ready_and_saves(env):
    out = extract(FULL_TEXT)
    assert out.ok and out.draft_id and out.missing_fields == [] and out.needs_confirmation == []
    assert out.reservation_draft.source.kind == SourceKind.TEXT
    saved = save(out.draft_id)
    assert saved.ok and saved.reservation.name == "제주 숙소"
    assert listed() == []


def test_missing_then_complete_then_save_then_move_into_jeju_room(env):
    out = extract()
    assert out.ok and out.draft_id and out.missing_fields == ["policy.cancel"]
    assert out.reservation_draft.policy.registered is False
    assert save(out.draft_id).error_code == ErrorCode.MISSING_INFO  # 누락 상태로는 저장 불가

    done = complete(out.draft_id, {"policy.cancel.free_deadline": FREE})
    assert done.ok and done.missing_fields == [] and done.ready_to_save
    tiers = done.reservation_draft.policy.cancel
    assert [t.fee_krw for t in tiers] == [0, 30000]  # 기한 순으로 정렬
    assert tiers[0].source.kind == SourceKind.USER_ANSWER and "12월 10일" in tiers[0].source.evidence
    assert tiers[1].source is None or tiers[1].source.kind != SourceKind.USER_ANSWER  # 확인서에서 읽은 구간은 그대로
    assert done.reservation_draft.policy.registered is True

    saved = save(out.draft_id)
    assert saved.ok and saved.reservation.location.kind == LocationKind.PERSONAL
    rid = saved.reservation.id
    assert listed() == []
    assert listed() == []  # 저장되면 초안은 삭제
    again = save(out.draft_id)  # 같은 초안을 한 번 더 저장: 오류 없이 이미 있는 예약을 돌려준다
    assert again.ok and again.deduplicated and again.reservation.id == rid
    assert "이미 등록된 예약" in again.message
    assert len(tools.list_reservations(ListReservationsIn(actor_id=U)).reservations) == 5  # 중복 생성 없음
    # T26: 남의 초안·없는 초안은 존재를 드러내지 않는다
    assert save(out.draft_id, actor=seed.JISU).error_code == ErrorCode.PERMISSION_DENIED
    assert save("DRF-없는초안").error_code == ErrorCode.PERMISSION_DENIED

    moved = tools.move_reservation(MoveLocationIn(actor_id=U, reservation_id=rid, to_room_id="G01"))
    assert moved.ok and moved.reservation.trip_id == seed.TRIP_JEJU
    impact = calc_impact(ReservationIdIn(actor_id=U, room_id="G01", reservation_id="R02"))
    assert rid in impact.affected_reservation_ids


def _count(actor=U):
    out = all_handlers()["list_reservations"](ListReservationsIn(actor_id=actor))
    assert out.ok
    return len(out.reservations), {r.id: r for r in out.reservations}


def test_demo_flow_reservation_counts_4_4_4_5_5(env):
    """4.1(3)~(4) 시연: 핸들러를 직접 불러 단계마다 예약 수를 센다 (MCP·LLM 을 거치지 않는다)."""
    h = all_handlers()
    n0, before = _count()
    assert n0 == 4 and "R01" not in before  # 시작: R01 없는 4건

    out = h["extract_reservation"](ExtractIn(actor_id=U, text=MISSING_TEXT, text_origin="user_text", conversation_id="c1"))
    assert out.draft_id and out.missing_fields == ["policy.cancel"]
    assert _count()[0] == 4  # 추출만으로는 예약이 생기지 않는다

    done = h["complete_draft"](CompleteDraftIn(actor_id=U, draft_id=out.draft_id, evidence="12월 10일 18시 전까지야",
                                               answers={"policy.cancel.free_deadline": FREE}))
    assert done.ready_to_save
    assert _count()[0] == 4  # 저장 가능해져도 save_reservation 전까지는 4건

    saved = h["save_reservation"](SaveReservationIn(actor_id=U, draft_id=out.draft_id))
    assert saved.ok
    rid = saved.reservation.id
    n2, after_save = _count()
    assert n2 == 5 and after_save[rid].location.kind == LocationKind.PERSONAL
    got = h["get_reservation"](ReservationIdIn(actor_id=U, reservation_id=rid)).reservation
    free = next(t for t in got.policy.cancel if t.fee_krw == 0)
    assert free.source.kind == SourceKind.USER_ANSWER and "18시" in free.source.evidence  # 보완한 기한의 출처

    moved = h["move_reservation"](MoveLocationIn(actor_id=U, reservation_id=rid, to_room_id="G01"))
    assert moved.ok and moved.reservation.id == rid and moved.reservation.trip_id == seed.TRIP_JEJU
    n3, after_move = _count()
    assert n3 == 5 and set(after_move) == set(after_save)  # 예약 ID 그대로, 총 5건
    assert after_move[rid].location.kind == LocationKind.ROOM and after_move[rid].location.room_id == "G01"

    impact = h["calc_impact"](ReservationIdIn(actor_id=U, room_id="G01", reservation_id="R02"))
    assert rid in impact.affected_reservation_ids  # 체험 R02 영향 대상에 새 숙소 포함


def test_complete_rejects_inconsistent_answers_and_keeps_draft(env):
    out = extract()
    after_use = complete(out.draft_id, {"policy.cancel.free_deadline": "2026-12-25T18:00:00+09:00"})
    assert not after_use.ok and after_use.error_code == ErrorCode.INVALID_INPUT  # 이용일 이후
    after_paid = complete(out.draft_id, {"policy.cancel.free_deadline": "2026-12-12T18:00:00+09:00"})
    assert not after_paid.ok and after_paid.error_code == ErrorCode.INVALID_INPUT  # 무료 기한이 유료 구간보다 늦음
    assert complete(out.draft_id, {"bogus": 1}).error_code == ErrorCode.INVALID_INPUT
    assert complete(out.draft_id, {"policy.cancel.free_deadline": FREE}, evidence=" ").error_code == ErrorCode.INVALID_INPUT
    assert listed()[0].missing_fields == ["policy.cancel"]
    assert complete(out.draft_id, {"policy.cancel.free_deadline": FREE}).ready_to_save


def test_two_drafts_same_account_do_not_mix(env):
    a = extract(MISSING_TEXT, conv="c1")
    b = extract(FULL_TEXT.replace("STAY-2026-0001", "STAY-2026-0002").replace("제주 숙소", "제주 숙소B"), conv="c1")
    other = extract(MISSING_TEXT.replace("R01", "R77"), conv="c2")
    assert {d.draft_id for d in listed()} == {a.draft_id, b.draft_id}
    assert complete(a.draft_id, {"policy.cancel.free_deadline": FREE}).ok
    by_id = {d.draft_id: d for d in listed()}
    assert by_id[a.draft_id].missing_fields == [] and by_id[b.draft_id].name != by_id[a.draft_id].name
    assert save(a.draft_id).ok
    assert [d.draft_id for d in listed()] == [b.draft_id]
    # 다른 대화의 초안은 이 대화에서 보완할 수 없다
    assert complete(other.draft_id, {"policy.cancel.free_deadline": FREE}, conv="c1").error_code == ErrorCode.PERMISSION_DENIED
    d = tools.HANDLERS["discard_draft"](DiscardDraftIn(actor_id=U, draft_id=b.draft_id, reason="잘못 읽음"))
    assert d.ok and listed() == []
    assert [x.draft_id for x in listed(conv="c2")] == [other.draft_id]


def test_other_users_cannot_see_complete_save_or_discard_draft(env):
    out = extract()
    nobody = complete("DRF-doesnotexist", {"policy.cancel.free_deadline": FREE}, actor=seed.JISU)
    other = complete(out.draft_id, {"policy.cancel.free_deadline": FREE}, actor=seed.JISU)
    assert other.error_code == ErrorCode.PERMISSION_DENIED
    assert (other.error, other.reservation_draft, other.draft_id) == (nobody.error, nobody.reservation_draft, nobody.draft_id)
    assert listed(actor=seed.JISU) == []
    assert save(out.draft_id, actor=seed.JISU).error_code == ErrorCode.PERMISSION_DENIED
    discard = tools.HANDLERS["discard_draft"](DiscardDraftIn(actor_id=seed.JISU, draft_id=out.draft_id))
    assert discard.error_code == ErrorCode.PERMISSION_DENIED
    assert listed()[0].draft_id == out.draft_id


def test_model_transcription_needs_confirmation_before_save(env):
    out = extract(FULL_TEXT, origin="model_transcription")
    assert out.ok and out.missing_fields == []
    assert set(out.needs_confirmation) >= {"amount_krw", "policy.cancel"}
    assert out.reservation_draft.source.kind == SourceKind.MODEL_TRANSCRIPTION
    blocked = save(out.draft_id)
    assert not blocked.ok and blocked.error_code == ErrorCode.MISSING_INFO
    step = complete(out.draft_id, {}, confirm=["amount_krw"], evidence="금액 맞아요")
    assert step.ok and not step.ready_to_save and "amount_krw" not in step.needs_confirmation
    final = complete(out.draft_id, {}, confirm=list(step.needs_confirmation), evidence="모두 맞아요")
    assert final.ready_to_save and save(out.draft_id).ok


def test_move_personal_to_room_with_several_trips_asks_which(env):
    saved = save(extract(FULL_TEXT).draft_id)
    with db.connect() as conn:  # 제주방에 다른 여행 예약이 하나 더 있는 상황
        conn.execute("UPDATE reservations SET payload=json_set(payload,'$.trip_id','TRIP_OTHER') WHERE id='R03'")
    r = tools.move_reservation(MoveLocationIn(actor_id=U, reservation_id=saved.reservation.id, to_room_id="G01"))
    assert not r.ok and r.error_code == ErrorCode.MISSING_INFO
    kept = tools.get_reservation(ReservationIdIn(actor_id=U, reservation_id=saved.reservation.id)).reservation
    assert kept.location.kind == LocationKind.PERSONAL
    # 사용자가 여행을 고르면 그 여행으로 이동한다. 방에 없는 여행은 거절한다.
    bad = tools.move_reservation(MoveLocationIn(actor_id=U, reservation_id=saved.reservation.id,
                                                to_room_id="G01", trip_id="TRIP_NOPE"))
    assert not bad.ok and bad.error_code == ErrorCode.INVALID_INPUT
    ok = tools.move_reservation(MoveLocationIn(actor_id=U, reservation_id=saved.reservation.id,
                                               to_room_id="G01", trip_id="TRIP_OTHER"))
    assert ok.ok and ok.reservation.trip_id == "TRIP_OTHER"


def test_resolved_note_lines_are_removed_after_completion(env):
    out = extract()
    assert "[확인 필요] policy.cancel" in out.reservation_draft.source.evidence
    done = complete(out.draft_id, {"policy.cancel.free_deadline": FREE})
    assert done.ok and "[확인 필요]" not in done.reservation_draft.source.evidence
    assert "[확인 필요]" not in save(out.draft_id).reservation.source.evidence  # 저장된 예약에도 남지 않는다


def test_resave_same_confirmation_after_move_returns_existing_but_conflict_and_t26_hold(env):
    out = extract()
    complete(out.draft_id, {"policy.cancel.free_deadline": FREE})
    rid = save(out.draft_id).reservation.id
    assert tools.move_reservation(MoveLocationIn(actor_id=U, reservation_id=rid, to_room_id="G01")).ok

    # 같은 확인서를 새 초안으로 다시 보완·저장: 이미 제주방으로 옮겨졌어도 오류 없이 기존 예약을 돌려준다
    again = extract()
    complete(again.draft_id, {"policy.cancel.free_deadline": FREE}, evidence="12/10 18시까지 무료라고 했어요")
    saved = save(again.draft_id)
    assert saved.ok and saved.deduplicated and saved.reservation.id == rid
    assert saved.reservation.location.room_id == "G01" and "이미 등록된 예약" in saved.message

    # 내용이 실제로 다르면 덮어쓰지 않고 지금처럼 CONFLICT
    changed = saved.reservation.model_copy(update={"amount_krw": (saved.reservation.amount_krw or 0) + 1})
    conflict = tools.save_reservation(SaveReservationIn(actor_id=U, room_id="G01", reservation=changed))
    assert not conflict.ok and conflict.error_code == ErrorCode.CONFLICT

    # T26: 요청자가 볼 수 없는 기존 예약이면 존재를 드러내지 않고 PERMISSION_DENIED (제주방 구성원이 아닌 사용자)
    outsider = seed.COLLEAGUE
    blocked = tools.save_reservation(SaveReservationIn(
        actor_id=outsider, reservation=saved.reservation.model_copy(update={"owner_id": outsider,
                                                                            "location": out.reservation_draft.location})))
    assert not blocked.ok and blocked.error_code == ErrorCode.PERMISSION_DENIED
