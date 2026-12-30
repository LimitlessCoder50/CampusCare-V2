from __future__ import annotations

import json
import queue
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timezone
from typing import Any, Generator, Sequence

from backend.config import SQLITE_DB_PATH, settings

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # pragma: no cover
    psycopg = None
    dict_row = None


class _PgConnectionPool:
    """Lightweight thread-safe PostgreSQL connection pool (KISS, zero extra dependencies)."""

    def __init__(self, dsn: str, max_size: int = 8) -> None:
        self._dsn = dsn
        self._pool: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=max_size)
        self._lock = threading.Lock()

    def _new_conn(self) -> Any:
        return psycopg.connect(
            self._dsn,
            row_factory=dict_row,
            autocommit=False,
            prepare_threshold=None,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=5,
        )

    def warm(self, count: int = 2) -> None:
        for _ in range(count):
            try:
                self._pool.put_nowait(self._new_conn())
            except queue.Full:
                break

    def acquire(self) -> Any:
        while True:
            try:
                conn = self._pool.get_nowait()
            except queue.Empty:
                return self._new_conn()
            if not conn.closed:
                return conn

    def release(self, conn: Any, broken: bool = False) -> None:
        if broken or conn.closed:
            try:
                conn.close()
            except Exception:
                pass
            return
        try:
            self._pool.put_nowait(conn)
        except queue.Full:
            try:
                conn.close()
            except Exception:
                pass

    def close_all(self) -> None:
        while True:
            try:
                conn = self._pool.get_nowait()
                conn.close()
            except queue.Empty:
                break
            except Exception:
                pass


_pg_pool: _PgConnectionPool | None = None
_pg_pool_lock = threading.Lock()


def _get_pg_pool() -> _PgConnectionPool:
    global _pg_pool
    if _pg_pool is None:
        with _pg_pool_lock:
            if _pg_pool is None:
                if psycopg is None:
                    raise RuntimeError("psycopg is required when DATABASE_URL points to PostgreSQL/Supabase.")
                _pg_pool = _PgConnectionPool(settings.DATABASE_URL, max_size=8)
    return _pg_pool


SQLITE_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS admin_users (
    id TEXT PRIMARY KEY,
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'meso_admin',
    is_active INTEGER NOT NULL DEFAULT 1,
    must_complete_setup INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS admin_otps (
    id TEXT PRIMARY KEY,
    admin_id TEXT NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
    email TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT 'password_reset'
        CHECK (purpose IN ('password_reset', 'email_change')),
    otp_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_admin_otps_lookup
    ON admin_otps(admin_id, purpose, created_at DESC);

CREATE TABLE IF NOT EXISTS maintenance_personnel (
    id TEXT PRIMARY KEY,
    sort_order INTEGER NOT NULL DEFAULT 100,
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    phone_number TEXT NOT NULL UNIQUE,
    specializations TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending_activation'
        CHECK (status IN ('pending_activation', 'active', 'inactive')),
    password_hash TEXT,
    activated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_personnel_status ON maintenance_personnel(status);
CREATE INDEX IF NOT EXISTS idx_personnel_sort_order ON maintenance_personnel(sort_order, last_name, first_name);

CREATE TABLE IF NOT EXISTS personnel_otps (
    id TEXT PRIMARY KEY,
    personnel_id TEXT NOT NULL REFERENCES maintenance_personnel(id) ON DELETE CASCADE,
    phone_number TEXT NOT NULL,
    otp_hash TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    verified_at TEXT,
    consumed_at TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_personnel_otps_lookup
    ON personnel_otps(personnel_id, created_at DESC);

CREATE TABLE IF NOT EXISTS work_requests (
    id TEXT PRIMARY KEY,
    tracking_code TEXT NOT NULL UNIQUE,
    requesting_office TEXT NOT NULL,
    requester_first_name TEXT NOT NULL,
    requester_middle_name TEXT,
    requester_last_name TEXT NOT NULL,
    request_type TEXT NOT NULL
        CHECK (length(trim(request_type)) > 0),
    request_type_other TEXT,
    location TEXT NOT NULL,
    description_of_work TEXT NOT NULL,
    date_start TEXT NOT NULL,
    date_finish TEXT NOT NULL,
    time_start TEXT,
    time_finish TEXT,
    time_duration TEXT,
    personnel_needed INTEGER CHECK (personnel_needed IS NULL OR personnel_needed >= 1),
    photo_url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'in_progress', 'on_hold', 'completed', 'rejected')),
    materials_availability TEXT
        CHECK (materials_availability IS NULL OR materials_availability IN ('Available', 'Not Available', 'Not Applicable')),
    recommending_approval INTEGER NOT NULL DEFAULT 0,
    recommending_approved_at TEXT,
    campus_director_approval INTEGER NOT NULL DEFAULT 0,
    campus_director_approved_at TEXT,
    rejection_reason TEXT,
    admin_notes TEXT,
    dispatched_at TEXT,
    completed_at TEXT,
    completion_remarks TEXT,
    completion_photo_url TEXT,
    completed_by_name TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_work_requests_status ON work_requests(status);
CREATE INDEX IF NOT EXISTS idx_work_requests_created_at ON work_requests(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_work_requests_tracking ON work_requests(tracking_code);
CREATE INDEX IF NOT EXISTS idx_work_requests_office ON work_requests(requesting_office);
CREATE INDEX IF NOT EXISTS idx_work_requests_type ON work_requests(request_type);

CREATE TABLE IF NOT EXISTS work_request_assignments (
    work_request_id TEXT NOT NULL REFERENCES work_requests(id) ON DELETE CASCADE,
    personnel_id TEXT NOT NULL REFERENCES maintenance_personnel(id) ON DELETE CASCADE,
    is_auto_matched INTEGER NOT NULL DEFAULT 0,
    assigned_at TEXT NOT NULL,
    notified_at TEXT,
    PRIMARY KEY (work_request_id, personnel_id)
);

CREATE INDEX IF NOT EXISTS idx_assignments_personnel
    ON work_request_assignments(personnel_id);

CREATE TABLE IF NOT EXISTS sms_logs (
    id TEXT PRIMARY KEY,
    work_request_id TEXT REFERENCES work_requests(id) ON DELETE SET NULL,
    personnel_id TEXT REFERENCES maintenance_personnel(id) ON DELETE SET NULL,
    recipient_name TEXT,
    recipient_phone TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN ('otp', 'dispatch', 'test')),
    message_body TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'simulated')),
    gateway_status_code INTEGER,
    gateway_response TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sms_logs_created_at ON sms_logs(created_at DESC);

CREATE TABLE IF NOT EXISTS email_logs (
    id TEXT PRIMARY KEY,
    work_request_id TEXT REFERENCES work_requests(id) ON DELETE SET NULL,
    recipient_email TEXT NOT NULL,
    subject TEXT NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('mailjet', 'smtp', 'simulated')),
    status TEXT NOT NULL CHECK (status IN ('sent', 'failed', 'simulated')),
    provider_response TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_email_logs_created_at ON email_logs(created_at DESC);

CREATE TABLE IF NOT EXISTS official_signatories (
    role_key TEXT PRIMARY KEY
        CHECK (role_key IN ('recommending', 'approved_by')),
    prefix_title TEXT,
    first_name TEXT NOT NULL,
    middle_name TEXT,
    last_name TEXT NOT NULL,
    position_title TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat()


def parse_utc_datetime(raw: Any) -> datetime:
    """DRY helper: parses a DB datetime or ISO-8601 string into an aware UTC datetime."""
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))


def serialize_value(val: Any) -> Any:
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc).isoformat()
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, (list, dict)):
        return json.dumps(val)
    return val


def parse_json_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x) for x in val]
    if isinstance(val, str):
        try:
            parsed = json.loads(val)
            if isinstance(parsed, list):
                return [str(x) for x in parsed]
        except json.JSONDecodeError:
            return []
    return []


def parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        return val != 0
    if isinstance(val, str):
        return val.lower() in ("1", "true", "t", "yes")
    return bool(val)


def format_person_name(
    first_name: str | None,
    middle_name: str | None,
    last_name: str | None,
) -> str:
    """DRY helper: composes a clean display name from atomic name columns."""
    parts = [p.strip() for p in (first_name, middle_name, last_name) if p and str(p).strip()]
    return " ".join(parts)


def normalize_row(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    for k, v in data.items():
        if isinstance(v, datetime):
            data[k] = v.astimezone(timezone.utc).isoformat()
        elif isinstance(v, date):
            data[k] = v.isoformat()
        elif hasattr(v, "hex") and not isinstance(v, (bytes, bytearray, str)):
            # UUID object returned by psycopg
            data[k] = str(v)
    return data


class DBConnection:
    """Thin parameterized query wrapper supporting Supabase PostgreSQL and local SQLite."""

    def __init__(self, raw_conn: Any, is_postgres: bool) -> None:
        self._conn = raw_conn
        self.is_postgres = is_postgres

    def _prepare(self, query: str, params: Sequence[Any] | None) -> tuple[str, tuple[Any, ...]]:
        if params is None:
            param_tuple: tuple[Any, ...] = ()
        else:
            param_tuple = tuple(self._adapt_param(p) for p in params)

        if self.is_postgres:
            return query, param_tuple
        return query.replace("%s", "?"), param_tuple

    def _adapt_param(self, val: Any) -> Any:
        if isinstance(val, bool) and not self.is_postgres:
            return 1 if val else 0
        if isinstance(val, (list, dict)):
            return json.dumps(val)
        if isinstance(val, datetime) and not self.is_postgres:
            return val.astimezone(timezone.utc).isoformat()
        if isinstance(val, date) and not self.is_postgres:
            return val.isoformat()
        return val

    def fetch_one(self, query: str, params: Sequence[Any] | None = None) -> dict[str, Any] | None:
        sql, bound = self._prepare(query, params)
        cur = self._conn.cursor()
        try:
            cur.execute(sql, bound)
            row = cur.fetchone()
            return normalize_row(row)
        finally:
            cur.close()

    def fetch_all(self, query: str, params: Sequence[Any] | None = None) -> list[dict[str, Any]]:
        sql, bound = self._prepare(query, params)
        cur = self._conn.cursor()
        try:
            cur.execute(sql, bound)
            rows = cur.fetchall()
            return [normalize_row(r) for r in rows if r is not None]
        finally:
            cur.close()

    def execute(self, query: str, params: Sequence[Any] | None = None) -> int:
        sql, bound = self._prepare(query, params)
        cur = self._conn.cursor()
        try:
            cur.execute(sql, bound)
            return cur.rowcount
        finally:
            cur.close()


@contextmanager
def get_db(readonly: bool = False) -> Generator[DBConnection, None, None]:
    if settings.is_postgres:
        pool = _get_pg_pool()
        raw = pool.acquire()
        wrapper = DBConnection(raw, is_postgres=True)
        broken = False
        try:
            raw.autocommit = readonly
            yield wrapper
            if not readonly:
                raw.commit()
        except Exception as exc:
            broken = isinstance(exc, psycopg.OperationalError) or raw.closed
            if not readonly and not raw.closed:
                try:
                    raw.rollback()
                except Exception:
                    broken = True
            raise
        finally:
            if not broken and not raw.closed and raw.autocommit:
                try:
                    raw.autocommit = False
                except Exception:
                    broken = True
            pool.release(raw, broken=broken)
        return

    SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(str(SQLITE_DB_PATH), check_same_thread=False)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA foreign_keys = ON;")
    raw.execute("PRAGMA busy_timeout = 5000;")
    wrapper = DBConnection(raw, is_postgres=False)
    try:
        yield wrapper
        raw.commit()
    except Exception:
        raw.rollback()
        raise
    finally:
        raw.close()


def init_database() -> None:
    """Initialize SQLite tables for local demo mode, or warm Postgres pool."""
    if settings.is_postgres:
        pool = _get_pg_pool()
        pool.warm(count=2)
        with get_db() as db:
            db.fetch_one("SELECT 1 AS ok")
        return

    SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw = sqlite3.connect(str(SQLITE_DB_PATH), check_same_thread=False)
    try:
        raw.execute("PRAGMA journal_mode = WAL;")
        raw.execute("PRAGMA foreign_keys = ON;")
        raw.executescript(SQLITE_SCHEMA_SQL)
        cols = {row[1] for row in raw.execute("PRAGMA table_info(admin_users)").fetchall()}
        if "must_complete_setup" not in cols:
            raw.execute("ALTER TABLE admin_users ADD COLUMN must_complete_setup INTEGER NOT NULL DEFAULT 0;")
        wr_cols = {row[1] for row in raw.execute("PRAGMA table_info(work_requests)").fetchall()}
        if "completion_photo_url" not in wr_cols:
            raw.execute("ALTER TABLE work_requests ADD COLUMN completion_photo_url TEXT;")
        raw.commit()
    finally:
        raw.close()


def close_database() -> None:
    """Cleanly close pooled PostgreSQL connections on shutdown."""
    global _pg_pool
    if _pg_pool is not None:
        _pg_pool.close_all()
        _pg_pool = None
