"""SQLite persistence. Unique indexes and transactions protect retries."""
from __future__ import annotations

import sqlite3
import os
from pathlib import Path

from datetime import datetime

from contracts import clock, seed
from contracts.models import Attendance, Condition, LocationKind, Reservation, Room

_path = Path("data.db")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

def init_db(path: str = "data.db") -> None:
    global _path
    if path == "data.db":
        path = os.environ.get("DB_PATH", path)
    _path = Path(path)
    with connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS rooms (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reservations (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL,
            dedupe_key TEXT UNIQUE, event_id TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS reservation_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, reservation_id TEXT NOT NULL,
            action TEXT NOT NULL, actor_id TEXT NOT NULL, at TEXT NOT NULL,
            before_payload TEXT, after_payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS attendances (
            trip_id TEXT NOT NULL, user_id TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY(trip_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS conditions (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS wait_tasks (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL, dedupe_key TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL, dedupe_key TEXT NOT NULL UNIQUE
        );
        CREATE TABLE IF NOT EXISTS notification_outbox (
            dedupe_key TEXT PRIMARY KEY, task_id TEXT NOT NULL,
            room_id TEXT NOT NULL, reservation_id TEXT NOT NULL,
            payload TEXT NOT NULL, state TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS action_records (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL, dedupe_key TEXT UNIQUE
        );
        CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS drafts (
            draft_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, room_id TEXT, conversation_id TEXT,
            payload TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS saved_drafts (
            draft_id TEXT PRIMARY KEY, actor_id TEXT NOT NULL, reservation_id TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS clock_state (
            id INTEGER PRIMARY KEY CHECK (id = 1), override_at TEXT
        );
        """)


def save_clock_override(at: datetime | None) -> None:
    """Share the web test clock with a separate scheduler process. None = real time."""
    with connect() as conn:
        conn.execute("INSERT INTO clock_state (id, override_at) VALUES (1, ?) "
                     "ON CONFLICT(id) DO UPDATE SET override_at=excluded.override_at",
                     (clock.to_kst(at).isoformat() if at else None,))


def load_clock_override() -> datetime | None:
    with connect() as conn:
        row = conn.execute("SELECT override_at FROM clock_state WHERE id=1").fetchone()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def is_empty() -> bool:
    """사용자가 한 명도 없으면 새 DB 로 본다 (시드 전 상태)."""
    with connect() as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None


def counts() -> dict:
    """상태 확인용 건수 (GET /health)."""
    with connect() as conn:
        return {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("users", "rooms", "reservations", "wait_tasks")}


def reset_to_seed() -> None:
    """contracts.seed 기준으로 초기화 (웹 테스트 도구에서 호출)."""
    init_db(str(_path))
    with connect() as conn:
        for table in ("notifications", "notification_outbox", "wait_tasks", "action_records", "reservation_history",
                      "reservations", "attendances", "conditions", "rooms", "users", "settings", "drafts", "saved_drafts"):
            conn.execute(f"DELETE FROM {table}")
        for item in seed.USERS:
            conn.execute("INSERT INTO users VALUES (?, ?)", (item.id, item.model_dump_json()))
        for item in seed.ROOMS:
            conn.execute("INSERT INTO rooms VALUES (?, ?)", (item.id, item.model_dump_json()))
        for item in seed.RESERVATIONS:
            conn.execute("INSERT INTO reservations (id, payload, dedupe_key) VALUES (?, ?, ?)",
                         (item.id, item.model_dump_json(), item.dedupe_key))
        for item in seed.ATTENDANCES:
            conn.execute("INSERT INTO attendances VALUES (?, ?, ?)",
                         (item.trip_id, item.user_id, item.model_dump_json()))
        for item in seed.CONDITIONS:
            conn.execute("INSERT INTO conditions VALUES (?, ?)", (item.id, item.model_dump_json()))
    # The test reset puts the demo at the base time; the scheduler process must follow it.
    save_clock_override(seed.BASE_TIME)
    install_calc_data_source()


class StoreDataSource:
    """Live, read-only adapter for the calculation engine's existing interface."""
    travel_lookup = None

    @property
    def buffer_minutes(self):
        """User-adjustable handling buffer (set_buffer_minutes). Defaults to the seed value."""
        with connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key='buffer_minutes'").fetchone()
        return int(row[0]) if row else seed.BUFFER_MINUTES

    @buffer_minutes.setter
    def buffer_minutes(self, minutes):
        self.set_buffer(minutes)

    def buffer_for(self, trip_id):
        """여행별 값이 있으면 그 값, 없으면 전역 기본값."""
        if trip_id:
            with connect() as conn:
                row = conn.execute("SELECT value FROM settings WHERE key=?", (f"buffer_minutes:{trip_id}",)).fetchone()
            if row:
                return int(row[0])
        return self.buffer_minutes

    def set_buffer(self, minutes, trip_id=None):
        key = f"buffer_minutes:{trip_id}" if trip_id else "buffer_minutes"
        with connect() as conn:
            conn.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(int(minutes))))

    def get_reservation(self, reservation_id):
        with connect() as conn:
            row = conn.execute("SELECT payload FROM reservations WHERE id=?", (reservation_id,)).fetchone()
            return Reservation.model_validate_json(row[0]) if row else None

    def trip_reservations(self, trip_id):
        with connect() as conn:
            return [item for item in (Reservation.model_validate_json(row[0])
                                      for row in conn.execute("SELECT payload FROM reservations"))
                    if item.trip_id == trip_id]

    def trip_attendances(self, trip_id):
        with connect() as conn:
            return [Attendance.model_validate_json(row[0]) for row in conn.execute(
                "SELECT payload FROM attendances WHERE trip_id=?", (trip_id,))]

    def trip_conditions(self, trip_id):
        with connect() as conn:
            return [item for item in (Condition.model_validate_json(row[0])
                                      for row in conn.execute("SELECT payload FROM conditions"))
                    if item.trip_id == trip_id]

    def can_access(self, actor_id, reservation):
        if reservation.location.kind != LocationKind.ROOM:
            return reservation.owner_id == actor_id
        with connect() as conn:
            row = conn.execute("SELECT payload FROM rooms WHERE id=?", (reservation.location.room_id,)).fetchone()
            return bool(row and actor_id in Room.model_validate_json(row[0]).member_ids)


def install_calc_data_source() -> None:
    from mcp_server.calc.data import set_data_source
    set_data_source(StoreDataSource())
