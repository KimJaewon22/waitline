"""Member 3 demo controls, notification routing, isolation, and fixed travel response."""
from concurrent.futures import ThreadPoolExecutor

import pytest

from contracts import clock, seed
from contracts.tool_specs import MockEventIn, SendCardIn, SendMessageIn, TravelTimeIn
from mcp_server.chat import tools
from mcp_server.chat.service import demo


@pytest.fixture(autouse=True)
def isolate_demo():
    demo.reset()
    yield
    demo.reset()
    clock.reset()


def test_event_stays_private_until_placed_and_never_duplicates():
    def inject():
        return tools.inject_mock_event(MockEventIn(actor_id=seed.USER, event_id="IMPORT-001"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: inject(), range(4)))
    assert all(out.ok for out in results)
    assert sum(not out.deduplicated for out in results) == 1
    assert not demo.state(seed.JISU)["messages"]
    assert "R06" not in {r["id"] for r in demo.state(seed.JISU, "G01")["reservations"]}
    blocked = tools.inject_mock_event(MockEventIn(actor_id=seed.JISU, event_id="IMPORT-001"))
    assert not blocked.ok and blocked.reservation is None
    with pytest.raises(PermissionError):
        demo.place_event(seed.USER, "G03")
    placed = demo.place_event(seed.USER, "G01")
    assert placed["reservation"]["location"]["room_id"] == "G01"
    assert demo.place_event(seed.USER, "G01")["deduplicated"]
    assert inject().reservation.version == 2
    assert sum(r["id"] == "R06" for r in demo.overview(seed.JISU)) == 1
    assert len(demo.state(seed.USER, "G01")["messages"]) == 1
    assert len(demo.state(seed.USER)["messages"]) == 1


def test_room_filter_includes_direct_notification_audience_and_private_reservations():
    args = SendMessageIn(actor_id=seed.USER, room_id="G01", text="지수에게만", user_id=seed.JISU)
    assert tools.send_message(args).ok
    assert tools.send_message(args).deduplicated
    assert len(demo.state(seed.JISU, "G01")["messages"]) == 1
    assert not demo.state(seed.MINSU, "G01")["messages"]
    assert not demo.state(seed.MINSU, "G01")["logs"]
    assert not tools.send_card(SendCardIn(actor_id=seed.USER, room_id="G01", reservation_id="R01",
                                          card_type="reservation")).ok
    assert not tools.send_message(SendMessageIn(actor_id=seed.USER, room_id="G01", user_id=seed.MOM,
                                               text="test")).ok
    demo.add_card(seed.USER, None, {"id": "R02"})
    assert demo.state(seed.USER)["messages"][-1]["content"]["card"]["id"] == "R02"
    assert not demo.state(seed.JISU)["messages"]
    with pytest.raises(PermissionError):
        demo.state(seed.USER, "G03")


def test_clock_scheduler_reset_and_travel_lookup(monkeypatch, tmp_path):
    from mcp_server.store import db
    db.init_db(str(tmp_path / "scheduler.sqlite"))
    out = tools.lookup_travel_time(TravelTimeIn(actor_id=seed.USER, origin="제주공항",
                                               destination_reservation_id="R03"))
    assert out.ok and out.travel_minutes == 40 and out.extra_buffer_minutes == 10
    assert not out.real_api and out.source.simulated
    assert not tools.lookup_travel_time(TravelTimeIn(actor_id=seed.USER, origin="김포공항",
                                                     destination_reservation_id="R03")).ok
    assert not tools.lookup_travel_time(TravelTimeIn(actor_id=seed.MOM, origin="제주공항",
                                                     destination_reservation_id="R03")).ok
    at = seed.BASE_TIME.replace(hour=17)
    assert demo.set_clock(at)["scheduler_ran"]
    observed = []
    monkeypatch.setattr("mcp_server.chat.service.scheduler.tick", lambda: observed.append(clock.now()))
    assert demo.set_clock(at)["scheduler_ran"] and observed == [at]
    demo.reset()
    assert demo.state(seed.USER)["now"] == seed.BASE_TIME.isoformat()
    assert not demo.state(seed.USER)["logs"]
