"""빌더 도구: get_context·list_room_members·search_reservations, BUILDER_ACTOR_ID 덮어쓰기, 구간별 출처."""
import pytest

from contracts import clock, seed
from contracts.models import SourceKind
from contracts.tool_specs import (Actor, ErrorCode, ExtractIn, ListRoomMembersIn, SearchReservationsIn,
                                  ReservationIdIn)
from mcp_server import builder_tools as bt
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.chat.service import demo
from mcp_server.extract import tools as extract
from mcp_server.server import all_handlers
from mcp_server.store import db


@pytest.fixture(params=["local", "team"])
def mode(request, monkeypatch, tmp_path):
    monkeypatch.delenv("BUILDER_ACTOR_ID", raising=False)
    previous = get_data_source()
    if request.param == "team":
        db.init_db(str(tmp_path / "b.sqlite"))
        db.reset_to_seed()
        monkeypatch.setattr(demo, "store_mode", "team")
    demo.reset()
    clock.reset()
    yield request.param
    demo.reset()
    set_data_source(previous)
    clock.reset()


def test_handlers_override_pending():
    h = all_handlers()
    for name in ("get_context", "list_room_members", "search_reservations"):
        assert h[name] is bt.HANDLERS[name]


def test_get_context_user(mode):
    out = bt.get_context(Actor(actor_id=seed.USER))
    assert out.ok and out.actor.id == seed.USER
    assert {r.id for r in out.rooms} == {"G01", "G02"}  # G03 은 싣지 않는다
    assert out.room is None and out.now is not None
    ids = {i for t in out.trips for i in t.reservation_ids}
    assert {"R01", "R03", "R04", "R05"} <= ids
    assert "R06" not in ids or all(t.trip_id for t in out.trips)
    assert "R02" in ids  # G01 방의 예약(지수 소유)도 구성원이라 보인다


def test_get_context_hides_other_private_and_rooms(mode):
    out = bt.get_context(Actor(actor_id=seed.USER))
    dump = out.model_dump_json()
    assert "G03" not in dump
    assert seed.COLLEAGUE not in dump


def test_get_context_room_permission(mode):
    ok = bt.get_context(Actor(actor_id=seed.USER, room_id="G01"))
    assert ok.ok and ok.room.id == "G01"
    for rid in ("G03", "G99"):
        denied = bt.get_context(Actor(actor_id=seed.USER, room_id=rid))
        assert not denied.ok and denied.error_code == ErrorCode.PERMISSION_DENIED
        assert denied.rooms == [] and denied.room is None and denied.trips == []
    # 같은 응답이라 존재 여부를 알 수 없다
    a = bt.get_context(Actor(actor_id=seed.USER, room_id="G03")).model_dump(exclude={"record"})
    b = bt.get_context(Actor(actor_id=seed.USER, room_id="G99")).model_dump(exclude={"record"})
    assert a == b


def test_get_context_unknown_actor(mode):
    out = bt.get_context(Actor(actor_id="u_nobody"))
    assert not out.ok and out.error_code == ErrorCode.PERMISSION_DENIED


def test_get_context_clock_flag(mode):
    clock.reset()
    if mode == "team":
        db.save_clock_override(None)
    assert bt.get_context(Actor(actor_id=seed.USER)).is_test_clock is False
    clock.set_now(seed.BASE_TIME)
    out = bt.get_context(Actor(actor_id=seed.USER))
    assert out.is_test_clock is True and out.now == seed.BASE_TIME


def test_get_context_team_db_override(monkeypatch, tmp_path):
    db.init_db(str(tmp_path / "c.sqlite"))
    db.reset_to_seed()
    monkeypatch.setattr(demo, "store_mode", "team")
    clock.reset()
    try:
        db.save_clock_override(seed.BASE_TIME)
        assert bt.get_context(Actor(actor_id=seed.USER)).is_test_clock is True
    finally:
        db.save_clock_override(None)


def test_list_room_members(mode):
    out = bt.list_room_members(ListRoomMembersIn(actor_id=seed.USER, room_id="G01"))
    assert out.ok and {u.id for u in out.members} == {seed.USER, seed.JISU, seed.MINSU}
    q = bt.list_room_members(ListRoomMembersIn(actor_id=seed.USER, room_id="G01", name_query="민수"))
    assert [u.id for u in q.members] == [seed.MINSU]
    none = bt.list_room_members(ListRoomMembersIn(actor_id=seed.USER, room_id="G01", name_query="없는이름"))
    assert none.ok and none.members == []


def test_list_room_members_denied(mode):
    for rid in ("G03", "G99"):
        out = bt.list_room_members(ListRoomMembersIn(actor_id=seed.USER, room_id=rid))
        assert not out.ok and out.error_code == ErrorCode.PERMISSION_DENIED and out.members == []


def test_search_reservations(mode):
    out = bt.search_reservations(SearchReservationsIn(actor_id=seed.USER, query="제주 숙소"))
    assert out.ok and "R01" in {r.id for r in out.reservations}
    assert out.record.tool == "search_reservations"
    other = bt.search_reservations(SearchReservationsIn(actor_id=seed.USER, query="제주 숙소", room_id="G03"))
    assert not other.ok and other.error_code == ErrorCode.PERMISSION_DENIED


# ---------- actor_id 덮어쓰기 ----------
@pytest.fixture
def team_db(monkeypatch, tmp_path):
    db.init_db(str(tmp_path / "o.sqlite"))
    db.reset_to_seed()
    monkeypatch.setattr(demo, "store_mode", "team")
    previous = get_data_source()
    db.install_calc_data_source()
    yield
    set_data_source(previous)
    demo.reset()
    clock.reset()


def test_actor_override_blocks_impersonation(monkeypatch, team_db):
    monkeypatch.setenv("BUILDER_ACTOR_ID", seed.USER)
    h = all_handlers()
    get = bt.with_actor_override(h["get_reservation"])
    # 지수 개인 예약은 없다 -> 지수 소유 개인 예약을 만들어 u_jisu 로 요청해 본다
    from contracts.models import ManagedLocation, LocationKind
    from contracts.tool_specs import SaveReservationIn
    base = next(r for r in seed.RESERVATIONS if r.id == "R04")
    secret = base.model_copy(update={"id": "RJ1", "owner_id": seed.JISU, "dedupe_key": "k:jisu-secret",
                                     "location": ManagedLocation(kind=LocationKind.PERSONAL),
                                     "trip_id": None, "external_ref": "JS-1"})
    assert h["save_reservation"](SaveReservationIn(actor_id=seed.JISU, reservation=secret)).ok

    out = get(ReservationIdIn(actor_id=seed.JISU, reservation_id="RJ1"))
    assert not out.ok and out.error_code == ErrorCode.PERMISSION_DENIED and out.reservation is None
    rec = out.record
    assert rec.actor_id == seed.USER
    assert rec.after["actor_overridden"] is True and rec.after["ignored_actor_id"] == seed.JISU
    assert "actor_overridden" in rec.input_summary

    search = bt.with_actor_override(h["search_reservations"])
    res = search(SearchReservationsIn(actor_id=seed.JISU, query="제주"))
    assert res.ok and all(r.owner_id == seed.USER or r.location.kind.value == "room" for r in res.reservations)
    assert "RJ1" not in {r.id for r in res.reservations}

    ctx = bt.with_actor_override(h["get_context"])(Actor(actor_id=seed.JISU))
    assert ctx.actor.id == seed.USER and {r.id for r in ctx.rooms} == {"G01", "G02"}


def test_actor_override_off(monkeypatch):
    monkeypatch.delenv("BUILDER_ACTOR_ID", raising=False)
    seen = []

    def fn(args):
        seen.append(args.actor_id)
        return bt.get_context(args)

    out = bt.with_actor_override(fn)(Actor(actor_id=seed.JISU))
    assert seen == [seed.JISU] and out.actor.id == seed.JISU
    assert not (out.record.after or {}).get("actor_overridden")


def test_build_server_applies_override(monkeypatch):
    pytest.importorskip("mcp")
    monkeypatch.setenv("BUILDER_ACTOR_ID", seed.USER)
    monkeypatch.setattr(db, "init_db", lambda *a, **k: None)
    from mcp_server.server import build_server
    import asyncio
    srv = build_server(use_store=False)
    res = asyncio.run(srv.call_tool("get_context", {"args": {"actor_id": seed.JISU}}))
    assert seed.USER in str(res)


# ---------- 구간별 출처 ----------
TEXT = """제주 체험 예약 확인서
예약번호: AB-1
이용일: 2026-12-20 10:00
예약 인원: 2명
결제 금액: 100,000원
취소 조건
12월 15일 18:00 전까지 무료 취소
12월 18일 18:00 전까지 수수료 30,000원
"""


def test_fee_tier_source_from_text():
    out = extract.extract_reservation(ExtractIn(actor_id=seed.USER, text=TEXT))
    tiers = out.reservation_draft.policy.cancel
    assert tiers
    for t in tiers:
        assert t.source is not None and t.source.kind == SourceKind.TEXT
        assert t.source.evidence == t.note and t.source.evidence in TEXT


def test_fee_tier_source_from_pdf(monkeypatch):
    import os
    from pathlib import Path
    samples = Path(__file__).parent / "extract_samples"
    pdfs = sorted(samples.glob("*.pdf"))
    if not pdfs:
        pytest.skip("PDF 샘플 없음")
    monkeypatch.setenv("EXTRACT_ALLOWED_DIRS", str(samples))
    out = extract.extract_reservation(ExtractIn(actor_id=seed.USER, file_path=str(pdfs[0])))
    assert out.ok
    tiers = out.reservation_draft.policy.cancel
    assert tiers and all(t.source and t.source.kind == SourceKind.PDF and t.source.evidence for t in tiers)
