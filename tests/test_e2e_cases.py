"""Proposal cases exercised against the registered MCP handlers and a seeded SQLite store."""
import json
from datetime import timedelta

import pytest

from contracts import clock, seed
from contracts.tool_specs import ErrorCode, TOOLS_BY_NAME
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.chat.service import demo
from mcp_server.server import all_handlers
from mcp_server.store import db
from mcp_server.store.tools import reservation_history
from web import next_actions


def at(day, hour, minute=0, second=0):
    return seed.BASE_TIME.replace(day=day, hour=hour, minute=minute, second=second)


@pytest.fixture(autouse=True)
def team(tmp_path, monkeypatch):
    previous_source = get_data_source()
    monkeypatch.setattr(db, "_path", tmp_path / "proposal.sqlite")
    monkeypatch.setattr(demo, "store_mode", "team")
    monkeypatch.delenv("BE_TEST_CONTROLS", raising=False)
    db.reset_to_seed()
    demo.reset()
    try:
        yield
    finally:
        demo.reset()
        clock.reset()
        set_data_source(previous_source)


HANDLERS = all_handlers()


def call(name, actor_id=seed.USER, **fields):
    args = TOOLS_BY_NAME[name].input_model(actor_id=actor_id, **fields)
    return HANDLERS[name](args)


def ok(name, **fields):
    out = call(name, **fields)
    assert out.ok, out.error
    return out


def decisions(rid):
    out = ok("calc_last_wait", reservation_id=rid)
    return {d.kind: d for d in out.decisions}


def create_wait():
    return ok("create_wait_task", room_id="G01", reservation_id="R02",
              target_user_id=seed.MINSU, check_at=at(10, 17)).tasks[0]


def assert_notifications(expected):
    cards = [m["card_type"] for m in demo.state(seed.USER, "G01")["messages"]
             if m["card_type"].startswith("wait_")]
    assert cards == expected
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM notifications").fetchone()[0] == len(expected)


def test_511_late_reply_splits_experience_and_lodging_decisions():
    assert decisions("R02")["keep"].status == "wait_ok"
    ok("record_attendance", actor_id=seed.MINSU, trip_id=seed.TRIP_JEJU, user_id=seed.MINSU,
       status="pending", expected_reply_at=at(11, 11))
    experience = decisions("R02")["keep"]
    assert experience.status == "reply_time_adjust"
    assert experience.deadline_at == at(10, 18)
    assert experience.last_wait_at == experience.deadline_at - timedelta(minutes=30)
    lodging = decisions("R01")
    assert lodging["keep"].status == "keepable"
    assert lodging["add_person"].status == "wait_ok"
    assert lodging["add_person"].last_wait_at == at(11, 14, 30)
    impact = ok("calc_impact", reservation_id="R02")
    times = {(d.reservation_id, d.kind): d.last_wait_at for d in impact.ordered_decisions}
    assert times["R02", "keep"] == at(10, 17, 30)
    assert times["R01", "add_person"] == at(11, 14, 30)


def denied_like_missing(name, rid, **fields):
    out = call(name, actor_id=seed.JISU, reservation_id=rid, **fields)
    missing = call(name, actor_id=seed.JISU, reservation_id="missing", **fields)
    assert not out.ok and out.error_code == ErrorCode.PERMISSION_DENIED
    assert out.reservation is None and not out.record.sources
    assert out.model_dump() == missing.model_dump()


def test_522_move_preserves_inventory_history_and_visibility():
    # test_reset("5.x") adds R07, yielding six rows. 5.2.2 uses the five seed.RESERVATIONS.
    def inventory():
        rows = ok("list_reservations").reservations
        assert len(rows) == 5
        return {r.id: r.location.room_id or r.location.kind.value for r in rows}

    locations = {"R01": "personal", "R02": "G01", "R03": "G01", "R04": "personal", "R05": "G02"}
    assert inventory() == locations
    # The seed lacks a vendor number. Record one so both number and prior history are observable.
    ref = "STAY-2026-0001"
    ok("correct_reservation", reservation_id="R01", changes={"external_ref": ref},
       source={"kind": "manual", "ref": "confirmation", "evidence": ref})
    prior = reservation_history(seed.USER, "R01")
    assert len(prior) == 1
    ok("move_reservation", reservation_id="R01", to_room_id="G01")
    assert inventory() == {**locations, "R01": "G01"}
    history = reservation_history(seed.USER, "R01")
    assert history[:-1] == prior and history[-1]["action"] == "moved"
    for key, room in (("before_payload", None), ("after_payload", "G01")):
        snapshot = json.loads(history[-1][key])
        assert snapshot["external_ref"] == ref and snapshot["location"]["room_id"] == room
    shared = ok("get_reservation", actor_id=seed.JISU, reservation_id="R01").reservation
    assert shared.external_ref == ref and shared.id == "R01"
    denied_like_missing("get_reservation", "R04")


def test_531_reply_suppresses_notification_and_requires_one_more_guest():
    create_wait()
    ok("test_set_clock", at=at(10, 16, 50))
    ok("record_attendance", actor_id=seed.MINSU, trip_id=seed.TRIP_JEJU,
       user_id=seed.MINSU, status="yes", room_id="G01")
    clock.set_now(at(10, 17))
    assert ok("test_run_due_tasks").tasks == []
    assert_notifications([])
    assert ok("calc_impact", reservation_id="R01").headcount_yes == 3
    assert ok("get_reservation", reservation_id="R01").reservation.party_size == 2
    notes = next_actions.suggestions(seed.USER, None, "R01")["notes"]
    assert any("1명 추가" in note for note in notes)
    assert decisions("R01")["add_person"].last_wait_at == at(11, 14, 30)


def test_532_pending_and_escalation_deliver_once_per_stage():
    task = create_wait()
    clock.set_now(at(10, 17))
    assert [t.id for t in ok("test_run_due_tasks").tasks] == [task.id]
    expected = ["wait_unanswered"]
    assert_notifications(expected)
    assert ok("test_run_due_tasks").tasks == []
    assert_notifications(expected)
    for when, card in ((at(10, 17, 30), "wait_escalation_emphasis"),
                       (at(10, 18), "wait_escalation_organizer")):
        ok("test_set_clock", at=when)
        ok("test_run_due_tasks")  # Deliver the outbox queued by the clock tick.
        expected.append(card)
        assert_notifications(expected)
        ok("test_set_clock", at=when)
        ok("test_run_due_tasks")
        assert_notifications(expected)


def test_533_airport_delay_exceeds_restaurant_deadline():
    for hour, margin in ((17, 50), (18, -10)):
        out = ok("calc_travel_feasibility", reservation_id="R03", origin="제주공항", arrival_at=at(20, hour))
        detail = out.record.after
        assert (detail["travel_minutes"], detail["extra_buffer_minutes"]) == (40, 10)
        assert out.travel_source.kind.value == "test_response"
        assert out.expected_arrival == at(20, hour, 50) and out.arrival_deadline == at(20, 18, 40)
        assert out.margin_minutes == margin and out.feasible == (margin >= 0)
    assert any("10분" in line for line in detail["reasoning"])
    assert any("시간 변경" in line for line in detail["suggestions"])


@pytest.mark.parametrize("target", [seed.R04, seed.R05], ids=["personal", "family"])
def test_T26_jisu_cannot_read_list_or_move_private_reservations(target):
    denied_like_missing("get_reservation", target.id)
    denied_like_missing("move_reservation", target.id, to_room_id="G01")
    # list has no owner or reservation-id selector. Trip scope filters private rows;
    # explicitly requesting a room outside the actor's membership denies the request.
    listed = call("list_reservations", actor_id=seed.JISU, trip_id=target.trip_id,
                  room_id=target.location.room_id)
    if target.location.room_id:
        assert not listed.ok and listed.error_code == ErrorCode.PERMISSION_DENIED
    assert listed.reservations == []
    payload = listed.model_dump_json()
    for private in (target.id, target.name, target.source.ref, target.source.evidence):
        assert private not in payload


@pytest.mark.xfail(strict=True, reason="T26 requires an explicit refusal. The personal trip list returns ok=True with no rows.")
def test_T26_personal_trip_list_returns_permission_denied():
    out = call("list_reservations", actor_id=seed.JISU, trip_id=seed.R04.trip_id)
    assert not out.ok and out.error_code == ErrorCode.PERMISSION_DENIED


@pytest.mark.parametrize(("when", "status", "fee", "deadline_day"), [
    (at(10, 17, 29, 59), "open", 0, 10),
    (at(10, 17, 30), "recommended_reached", 0, 10),
    (at(10, 17, 59, 59), "recommended_reached", 0, 10),
    (at(10, 18), "open", 20_000, 11),
])
def test_deadline_before_1730_and_fee_changes_at_1800(when, status, fee, deadline_day):
    # Decision time is strictly before 17:30 for the free tier to be "open".
    # Exactly 17:30 is already "recommended_reached". Wording is a separate decision.
    clock.set_now(when)
    wait = ok("calc_last_wait", reservation_id="R02")
    cancel = next(d for d in wait.decisions if d.kind == "cancel")
    assert (cancel.status, cancel.deadline_at, cancel.last_wait_at) == (
        status, at(deadline_day, 18), at(deadline_day, 17, 30))
    assert wait.applied_tier.fee_krw == ok("calc_cost", reservation_id="R02").fee_krw == fee
