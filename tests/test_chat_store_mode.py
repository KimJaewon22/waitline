"""Web/MCP integration boundaries use the selected upstream, including its authorization errors."""

import pytest

from contracts import clock, seed
from contracts.models import ActionRecord, LocationKind, ManagedLocation, Source, SourceKind
from contracts.tool_specs import ActionOut, ErrorCode, ListReservationsOut, ReservationOut
from mcp_server.chat.service import DemoState
from mcp_server.store import db, tools


@pytest.fixture
def store(monkeypatch):
    """Substitute the published team contract without any fallback access to chat's seed data."""
    table = {r.id: r.model_copy(deep=True) for r in seed.RESERVATIONS}
    calls = []

    def listing(args):
        calls.append(("list", args.actor_id, args.room_id))
        return ListReservationsOut(reservations=list(table.values()))

    def get(args):
        calls.append(("get", args.actor_id, args.room_id))
        row = table.get(args.reservation_id)
        return ReservationOut(reservation=row) if row else ReservationOut(ok=False, error_code=ErrorCode.NOT_FOUND)

    def save(args):
        calls.append(("save", args.actor_id, args.room_id))
        table[args.reservation.id] = args.reservation.model_copy(deep=True)
        return ReservationOut(reservation=table[args.reservation.id])

    def move(args):
        calls.append(("move", args.actor_id, args.room_id))
        row = table[args.reservation_id]
        row.location = ManagedLocation(kind=LocationKind.ROOM, room_id=args.to_room_id)
        row.version += 1
        return ReservationOut(reservation=row)

    monkeypatch.setattr(tools, "list_reservations", listing)
    monkeypatch.setattr(tools, "get_reservation", get)
    monkeypatch.setattr(tools, "save_reservation", save)
    monkeypatch.setattr(tools, "move_reservation", move)
    yield table, calls
    clock.reset()


def test_team_list_and_reads_are_real_and_room_scoped(store):
    table, calls = store
    demo = DemoState(store_mode="team")
    table["R01"].amount_krw = 170000
    assert next(r for r in demo.overview(seed.USER) if r["id"] == "R01")["amount_krw"] == 170000
    assert "R01" not in {r["id"] for r in demo.overview(seed.JISU)}
    demo.add_card(seed.USER, None, {"id": "R01"})
    assert demo.state(seed.USER)["messages"][0]["content"]["card"]["amount_krw"] == 170000
    with pytest.raises(PermissionError):
        demo.add_card(seed.USER, "G01", {"id": "R01"})
    assert ("get", seed.USER, "G01") in calls
    assert all(r["location"]["room_id"] == "G01" for r in demo.state(seed.JISU, "G01")["reservations"])


def test_team_event_write_move_and_retry_after_process_restart(store):
    table, calls = store
    demo = DemoState(store_mode="team")
    assert demo.inject_event(seed.USER)["ok"] and table["R06"].location.kind == LocationKind.UNASSIGNED
    assert "R06" not in {r["id"] for r in demo.overview(seed.JISU)}
    with pytest.raises(PermissionError):
        demo.place_event(seed.USER, "G03")
    demo.place_event(seed.USER, "G01")
    restarted = DemoState(store_mode="team")
    assert restarted.inject_event(seed.USER)["deduplicated"]
    assert restarted.place_event(seed.USER, "G01")["deduplicated"]
    assert table["R06"].location.room_id == "G01"
    assert [name for name, *_ in calls].count("save") == 1
    assert [name for name, *_ in calls].count("move") == 1


def test_team_write_failure_is_logged_and_never_appears_as_local_success(store, monkeypatch):
    table, _ = store
    demo = DemoState(store_mode="team")
    monkeypatch.setattr(tools, "save_reservation",
                        lambda args: ReservationOut(ok=False, error_code=ErrorCode.TOOL_FAILURE))
    with pytest.raises(RuntimeError):
        demo.inject_event(seed.USER)
    assert "R06" not in table
    assert not demo.state(seed.USER)["messages"]
    assert demo.state(seed.USER)["logs"][-1]["ok"] is False


def test_team_store_connects_and_startup_never_resets_database(monkeypatch, tmp_path):
    monkeypatch.setenv("BE_STORE_MODE", "team")
    db.init_db(str(tmp_path / "team.sqlite"))
    db.reset_to_seed()
    calls = []
    monkeypatch.setattr(db, "reset_to_seed", lambda: calls.append("db"))
    demo = DemoState()
    demo.reset()
    assert not calls
    assert {r["id"] for r in demo.overview(seed.USER)} == {"R01", "R02", "R03", "R04", "R05"}
    demo.reset_test(seed.USER)
    assert calls == ["db"]
    clock.reset()


@pytest.mark.parametrize("url, expected", [
    ("https://example.test/manage", "https://example.test/manage"),
    ("http://example.test/manage", None), ("javascript:alert(1)", None),
])
def test_team_action_real_management_link_and_private_group_overview(store, monkeypatch, url, expected):
    demo = DemoState(store_mode="team")
    recorded = []

    def record(args):
        recorded.append(args)
        return ActionOut(action=ActionRecord(id="A1", actor_id=args.actor_id,
                         kind=args.kind, reservation_id=args.reservation_id, recorded_at=seed.BASE_TIME),
                         management_page_url=url)

    monkeypatch.setattr(tools, "record_reservation_action", record)
    result = demo.record_action(seed.JISU, None, "R02", "guide_management_page")
    assert result.get("management_page_url") == expected and not result["vendor_confirmed"]
    assert recorded[0].actor_id == seed.JISU and recorded[0].room_id is None
    assert demo.state(seed.JISU)["actions"][0]["reservation_id"] == "R02"
    assert demo.state(seed.JISU, "G01")["actions"][0]["reservation_id"] == "R02"
    assert demo.state(seed.USER, "G02")["actions"] == []


def test_trusted_confirmation_requires_matching_reservation():
    proof = Source(kind=SourceKind.PDF, ref="internal:confirmed", evidence="예약 취소 완료를 검증")
    demo = DemoState(confirmation_verifier=lambda actor, r, raw: ("R02", proof))
    with pytest.raises(ValueError):
        demo.record_action(seed.USER, None, "R01", "confirmation_evidence", evidence_bytes=b"data")
    demo.confirmation_verifier = lambda actor, r, raw: (r.id, proof)
    result = demo.record_action(seed.USER, None, "R01", "confirmation_evidence", evidence_bytes=b"data")
    assert result["evidence"]["ref"] == proof.ref
    assert result["vendor_confirmed"] is False
