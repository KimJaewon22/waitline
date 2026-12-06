"""갈래 C: 심사용 테스트 MCP 도구(test_set_clock·test_reset·test_run_due_tasks)와 시드 보강."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from contracts import clock, seed
from contracts import tool_specs as spec
from contracts.tool_specs import Actor, CreateWaitTaskIn, ListReservationsIn
from mcp_server.calc.data import get_data_source, set_data_source
from mcp_server.chat import tools as chat
from mcp_server.chat.service import demo
from mcp_server.server import all_handlers
from mcp_server.store import db, tools as store

TAG = "[심사용 테스트 기능]"
AT_1700 = seed.BASE_TIME.replace(hour=17)


@pytest.fixture
def local(monkeypatch):
    monkeypatch.delenv("BE_TEST_CONTROLS", raising=False)
    demo.reset()
    yield
    demo.reset()
    clock.reset()


@pytest.fixture
def team(monkeypatch, tmp_path):
    """DB 파일은 비어 있다(테이블만). 시드는 test_reset 이 넣어야 한다."""
    monkeypatch.delenv("BE_TEST_CONTROLS", raising=False)
    previous = get_data_source()
    db.init_db(str(tmp_path / "t.sqlite"))
    monkeypatch.setattr(demo, "store_mode", "team")
    demo.reset()
    yield
    demo.reset()
    set_data_source(previous)
    clock.reset()


def _ids():
    with db.connect() as conn:
        return {r[0] for r in conn.execute("SELECT id FROM reservations")}


def _count(table):
    with db.connect() as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def _wait_task(at=AT_1700):
    out = store.create_wait_task(CreateWaitTaskIn(actor_id=seed.USER, room_id="G01", reservation_id="R02",
                                                  target_user_id=seed.MINSU, check_at=at))
    assert out.ok
    return out.tasks[0]


def _wait_cards(actor=seed.USER):
    return [m for m in demo.state(actor, "G01")["messages"] if m["card_type"] == "wait_unanswered"]


def test_new_tools_are_implemented_not_placeholders():
    handlers = all_handlers()
    for name in ("test_set_clock", "test_reset", "test_run_due_tasks"):
        assert handlers[name].__module__ == "mcp_server.chat.tools"
    assert handlers["test_inject_event"].__name__ == "inject_mock_event"


def test_reset_41_starts_without_r01_four_reservations(local):
    out = chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="4.1"))
    assert out.ok and out.message.startswith(TAG) and "4.1" in out.message
    assert out.record.tool == "test_reset" and out.record.ok and out.now == seed.BASE_TIME
    rows = {r["id"]: r for r in demo.overview(seed.USER)}
    assert set(rows) == {"R02", "R03", "R04", "R05"}
    assert rows["R04"]["location"]["kind"] == "personal"
    assert {i for i in rows if rows[i]["location"].get("room_id") == "G01"} == {"R02", "R03"}
    assert {i for i in rows if rows[i]["location"].get("room_id") == "G02"} == {"R05"}
    assert rows["R02"]["trip_id"] == rows["R03"]["trip_id"] == seed.TRIP_JEJU
    assert rows["R04"]["trip_id"] == seed.TRIP_BUSAN
    # 실행 내역은 초기화 뒤에 남는다
    assert any(log["tool"] == "test_reset" for log in demo.state(seed.USER)["logs"])


def test_reset_5x_is_the_five_reservations_of_5_2_2(local):
    out = chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.x"))
    assert out.ok and out.message.startswith(TAG)
    rows = {r["id"]: r for r in demo.overview(seed.USER)}
    assert set(rows) == {"R01", "R02", "R03", "R04", "R05"}  # 5.2.2: 시작 5건 (R07 없음)
    assert {i for i, r in rows.items() if r["location"]["kind"] == "personal"} == {"R01", "R04"}


def test_reset_513_adds_other_trip_reservation(local):
    out = chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.1.3"))
    assert out.ok and out.message.startswith(TAG)
    rows = {r["id"]: r for r in demo.overview(seed.USER)}
    assert set(rows) == {"R01", "R02", "R03", "R04", "R05", "R07"}
    assert rows["R01"]["location"]["kind"] == "personal" and rows["R01"]["trip_id"] == seed.TRIP_JEJU
    assert {i for i, r in rows.items() if r["location"]["kind"] == "personal"} == {"R01", "R04"}  # 5.2.2: 개인 2건
    assert rows["R07"]["location"]["room_id"] == "G01" and rows["R07"]["trip_id"] != seed.TRIP_JEJU
    assert "R04" not in {r["id"] for r in demo.overview(seed.JISU)}  # 지수는 개인 부산 숙소를 못 본다


def test_reset_rejects_unknown_scenario_and_outsiders(local):
    with pytest.raises(Exception):
        spec.TestResetIn(actor_id=seed.USER, scenario="9.9")
    for actor, room in ((seed.COLLEAGUE, None), ("u_nobody", None), (seed.JISU, "G02"), (seed.MINSU, "G03")):
        out = chat.test_reset(spec.TestResetIn(actor_id=actor, room_id=room, scenario="4.1"))
        assert not out.ok and out.error_code == "permission_denied" and out.error.startswith(TAG)
    assert {"R01", "R02"} <= {r["id"] for r in demo.overview(seed.USER)}  # 상태 그대로


def test_disabled_controls_block_all_test_tools(local, monkeypatch):
    monkeypatch.setenv("BE_TEST_CONTROLS", "0")
    assert not chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="4.1")).ok
    assert not chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.USER, at=AT_1700)).ok
    assert not chat.test_run_due_tasks(Actor(actor_id=seed.USER)).ok
    assert clock.now() == seed.BASE_TIME


def test_team_reset_seeds_empty_db_for_both_scenarios(team):
    assert _ids() == set()
    assert chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="4.1")).ok
    assert _ids() == {"R02", "R03", "R04", "R05"}
    assert _count("attendances") == 3 and _count("conditions") == 1 and _count("wait_tasks") == 0
    assert clock.now() == seed.BASE_TIME
    _wait_task()
    assert _count("wait_tasks") == 1
    assert chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.1.3")).ok
    assert _ids() == {"R01", "R02", "R03", "R04", "R05", "R07"}
    assert _count("wait_tasks") == 0  # 초기화하면 대기 작업도 사라진다
    listed = store.list_reservations(ListReservationsIn(actor_id=seed.USER))
    assert {r.id for r in listed.reservations} == {"R01", "R02", "R03", "R04", "R05", "R07"}


def test_team_reset_requires_membership_and_leaves_db_untouched(team):
    assert chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.x")).ok
    out = chat.test_reset(spec.TestResetIn(actor_id=seed.COLLEAGUE, scenario="4.1"))
    assert not out.ok and out.error_code == "permission_denied"
    assert "R01" in _ids()


def test_set_clock_moves_time_runs_tick_and_returns_processed_tasks(team):
    chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.x"))
    task = _wait_task()
    early = chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.USER, at=AT_1700 - timedelta(minutes=30)))
    assert early.ok and early.message.startswith(TAG) and early.tasks == []
    out = chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.USER, at=AT_1700))
    assert out.ok and out.now == AT_1700 and out.message.startswith(TAG) and "17:00" in out.message
    assert [t.id for t in out.tasks] == [task.id] and out.tasks[0].status.value == "done"
    assert out.record.tool == "test_set_clock" and out.record.ok
    assert _count("notification_outbox") == 1
    back = chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.USER, at=None))
    assert back.ok and "실제 시각" in back.message and back.tasks == []
    assert db.load_clock_override() is None and abs((clock.now() - back.now).total_seconds()) < 60


def test_set_clock_rejects_outsider_without_moving_time(team):
    out = chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.COLLEAGUE, at=AT_1700))
    assert not out.ok and out.error_code == "permission_denied"
    assert clock.now() == seed.BASE_TIME


def test_run_due_twice_at_same_time_sends_one_notification(team):
    """기획서 5.3.2: 같은 시각 두 번 실행해도 알림은 1건."""
    chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.x"))
    task = _wait_task()
    clock.set_now(AT_1700)  # 시각만 옮기고 tick 은 돌리지 않는다
    first = chat.test_run_due_tasks(Actor(actor_id=seed.USER))
    second = chat.test_run_due_tasks(Actor(actor_id=seed.USER))
    assert first.ok and second.ok and first.message.startswith(TAG) and second.message.startswith(TAG)
    assert [t.id for t in first.tasks] == [task.id]
    assert second.tasks == []
    assert first.record.tool == "test_run_due_tasks"
    assert len(_wait_cards()) == 1 and len(_wait_cards(seed.JISU)) == 1
    assert _count("notification_outbox") == 1 and _count("notifications") == 1
    # 시각 변경(tick)으로 이미 처리한 뒤에 눌러도 마찬가지
    chat.test_set_clock(spec.TestSetClockIn(actor_id=seed.USER, at=AT_1700))
    third = chat.test_run_due_tasks(Actor(actor_id=seed.USER))
    assert third.tasks == [] and len(_wait_cards()) == 1 and _count("notifications") == 1


def test_run_due_only_touches_rooms_the_actor_belongs_to(team):
    chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.x"))
    _wait_task()
    clock.set_now(AT_1700)
    other = chat.test_run_due_tasks(Actor(actor_id=seed.MOM))  # 어머니는 G02 만
    assert other.ok and other.tasks == [] and _count("notification_outbox") == 0
    denied = chat.test_run_due_tasks(Actor(actor_id=seed.COLLEAGUE))
    assert not denied.ok and denied.error_code == "permission_denied"
    assert chat.test_run_due_tasks(Actor(actor_id=seed.JISU, room_id="G02")).error_code == "permission_denied"
    assert len(chat.test_run_due_tasks(Actor(actor_id=seed.USER)).tasks) == 1


def test_run_due_in_local_demo_reports_no_tasks(local):
    out = chat.test_run_due_tasks(Actor(actor_id=seed.USER))
    assert out.ok and out.tasks == [] and out.message.startswith(TAG)


def test_other_trip_reservation_in_same_room_gets_no_notification(team):
    """5.1.3: 제주방의 다른 여행 예약(R07)에는 알림이 가지 않는다."""
    chat.test_reset(spec.TestResetIn(actor_id=seed.USER, scenario="5.1.3"))
    _wait_task()
    clock.set_now(AT_1700)
    chat.test_run_due_tasks(Actor(actor_id=seed.USER))
    with db.connect() as conn:
        outbox = {r[0] for r in conn.execute("SELECT reservation_id FROM notification_outbox")}
        r07 = store._reservation(conn, "R07")
        r02 = store._reservation(conn, "R02")
        assert store.pending_user_ids(conn, r07) == []
        assert store.pending_user_ids(conn, r02) == [seed.MINSU]
    assert outbox == {"R02"} and r07.trip_id != r02.trip_id
    assert {m["reservation_id"] for m in demo.state(seed.USER, "G01")["messages"]} == {"R02"}
    assert "R07" in {r["id"] for r in demo.state(seed.JISU, "G01")["reservations"]}


def test_user_name_is_changhyun():
    assert {u.id: u.name for u in seed.USERS}[seed.USER] == "총무"
    assert not any(u.name == "사용자" for u in seed.USERS)


def test_web_switch_list_has_mom_and_shows_changhyun(monkeypatch):
    for key in ("BE_AGENT_URL", "BE_AGENT_TOKEN", "BE_TEST_CONTROLS", "BE_STORE_MODE"):
        monkeypatch.delenv(key, raising=False)
    from web.app import create_app
    with TestClient(create_app(), base_url="http://127.0.0.1:8000") as client:
        state = client.get("/api/state").json()
        names = {u["id"]: u["name"] for u in state["actors"]}
        assert names[seed.USER] == "총무" and names[seed.MOM] == "어머니"
        switched = client.post("/api/test/switch-user", json={"actor_id": "u_mom"})
        assert switched.status_code == 200 and switched.json()["actor_id"] == seed.MOM
    clock.reset()

