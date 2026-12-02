"""에스컬레이션 리뷰 후속: 발송 직전 단계 조건 재확인과 알림 단위 오류 격리."""
from datetime import timedelta

from contracts.models import Reservation
from mcp_server.store import db, scheduler, tools

from tests.scenarios.test_escalation import at, cards, setup, step


def _update_policy(rid, fn):
    with db.connect() as conn:
        row = conn.execute("SELECT payload FROM reservations WHERE id=?", (rid,)).fetchone()
        r = fn(Reservation.model_validate_json(row[0]))
        conn.execute("UPDATE reservations SET payload=? WHERE id=?", (r.model_dump_json(), rid))


def test_organizer_stage_cancelled_if_deadline_extended_before_send(store_env):
    demo = setup()
    at(hours=1)
    step(demo)
    at(hours=2)
    scheduler.tick()  # 3차 대기열 등록
    assert len(tools.pending_notifications()) == 1

    def extend(r):
        r.policy.cancel[0].deadline = r.policy.cancel[0].deadline + timedelta(days=1)
        return r
    _update_policy("R02", extend)
    demo.deliver_wait_outbox()
    assert cards(demo) == ["wait_unanswered"]
    assert tools.pending_notifications() == []


def test_unregistered_policy_never_sends_or_crashes(store_env):
    demo = setup()
    at(hours=1)
    step(demo)
    at(hours=2)
    scheduler.tick()

    def unknown(r):
        r.policy.registered = False
        r.policy.cancel = []
        return r
    _update_policy("R02", unknown)
    demo.deliver_wait_outbox()  # 예외 없이 접힌다
    assert cards(demo) == ["wait_unanswered"]
    scheduler.tick()
    assert tools.pending_notifications() == []


def test_one_bad_notification_does_not_block_others(store_env, monkeypatch):
    demo = setup()
    at(hours=1)
    scheduler.tick()
    original = demo._deliver_queued
    calls = []

    def flaky(queued):
        calls.append(queued["dedupe_key"])
        raise RuntimeError("boom")
    monkeypatch.setattr(demo, "_deliver_queued", flaky)
    demo.deliver_wait_outbox()  # 예외가 밖으로 새지 않는다
    assert calls
    monkeypatch.setattr(demo, "_deliver_queued", original)
    demo.deliver_wait_outbox()
    assert cards(demo) == ["wait_unanswered"]
