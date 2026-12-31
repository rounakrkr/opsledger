"""SQLite schema, strict constraints, per-session sandbox isolation, and trace logging."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

SCHEMA_VERSION = 2

SCHEMA_SQL = """
PRAGMA user_version = 2;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    customer_name TEXT NOT NULL,
    email TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('STANDARD', 'PRO', 'ENTERPRISE')),
    region TEXT NOT NULL CHECK (region IN ('IN', 'US', 'EU')),
    refund_count_90d INTEGER NOT NULL DEFAULT 0 CHECK (refund_count_90d >= 0),
    fraud_hold INTEGER NOT NULL DEFAULT 0 CHECK (fraud_hold IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES accounts(account_id),
    item_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN ('electronics', 'apparel', 'accessories', 'home', 'final_sale')),
    item_price_paise INTEGER NOT NULL CHECK (item_price_paise >= 0),
    shipping_paise INTEGER NOT NULL CHECK (shipping_paise >= 0),
    total_paid_paise INTEGER NOT NULL CHECK (total_paid_paise >= 0),
    payment_status TEXT NOT NULL CHECK (payment_status IN ('PAID', 'UNPAID')),
    currency TEXT NOT NULL DEFAULT 'INR',
    order_date TEXT NOT NULL,
    delivered_date TEXT,
    status TEXT NOT NULL CHECK (status IN (
        'PROCESSING', 'PACKED', 'IN_TRANSIT', 'DELIVERED',
        'CANCELLED', 'REFUNDED', 'CANCELLED_REFUND_ESCALATED'
    )),
    opened INTEGER NOT NULL DEFAULT 0 CHECK (opened IN (0, 1)),
    defect_verified INTEGER NOT NULL DEFAULT 0 CHECK (defect_verified IN (0, 1)),
    chargeback_active INTEGER NOT NULL DEFAULT 0 CHECK (chargeback_active IN (0, 1)),
    chaos_scenario TEXT NOT NULL DEFAULT 'NONE' CHECK (chaos_scenario IN (
        'NONE', 'TEMP_503', 'CANCEL_SHIP_TIMEOUT_REFUND', 'LOST_ACK'
    )),
    customer_notes TEXT NOT NULL DEFAULT '',
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1)
);

CREATE TABLE IF NOT EXISTS shipments (
    shipment_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL UNIQUE REFERENCES orders(order_id),
    carrier TEXT NOT NULL,
    tracking_code TEXT NOT NULL,
    shipment_status TEXT NOT NULL CHECK (shipment_status IN (
        'PENDING', 'PACKED', 'IN_TRANSIT', 'DELIVERED', 'LOST', 'CANCELLED'
    )),
    promised_delivery_date TEXT NOT NULL,
    actual_delivery_date TEXT,
    damaged_in_transit_verified INTEGER NOT NULL DEFAULT 0 CHECK (damaged_in_transit_verified IN (0, 1)),
    carrier_notes TEXT NOT NULL DEFAULT '',
    cancelled_at TEXT
);

CREATE TABLE IF NOT EXISTS proposals (
    proposal_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    reason TEXT NOT NULL,
    intent_version INTEGER NOT NULL,
    order_version INTEGER NOT NULL,
    policy_version TEXT NOT NULL,
    gross_paise INTEGER NOT NULL CHECK (gross_paise >= 0),
    fee_paise INTEGER NOT NULL CHECK (fee_paise >= 0),
    shipping_refund_paise INTEGER NOT NULL CHECK (shipping_refund_paise >= 0),
    refund_paise INTEGER NOT NULL CHECK (refund_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    planned_actions_json TEXT NOT NULL,
    applied_rules_json TEXT NOT NULL,
    overridden_rules_json TEXT NOT NULL,
    chaos_mode INTEGER NOT NULL DEFAULT 0 CHECK (chaos_mode IN (0, 1)),
    idempotency_key TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN (
        'PENDING', 'EXECUTING', 'SUCCEEDED', 'REJECTED',
        'SUPERSEDED', 'EXPIRED', 'ESCALATED', 'FAILED'
    )),
    execution_phase TEXT NOT NULL DEFAULT 'NOT_STARTED' CHECK (execution_phase IN (
        'NOT_STARTED', 'APPROVED', 'SHIPMENT_CANCELLED',
        'REFUND_IN_PROGRESS', 'RECONCILING', 'FINISHED'
    )),
    outcome_code TEXT,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    chat_trace_id TEXT,
    approval_trace_id TEXT,
    execution_token TEXT,
    execution_started_at TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS gateway_txns (
    gateway_txn_id TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    request_fingerprint TEXT NOT NULL,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
    currency TEXT NOT NULL DEFAULT 'INR',
    status TEXT NOT NULL CHECK (status IN ('COMMITTED')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS refunds (
    refund_id TEXT PRIMARY KEY,
    order_id TEXT NOT NULL REFERENCES orders(order_id),
    idempotency_key TEXT NOT NULL,
    proposal_id TEXT REFERENCES proposals(proposal_id),
    amount_paise INTEGER NOT NULL CHECK (amount_paise >= 0),
    restocking_fee_paise INTEGER NOT NULL DEFAULT 0 CHECK (restocking_fee_paise >= 0),
    shipping_refund_paise INTEGER NOT NULL DEFAULT 0 CHECK (shipping_refund_paise >= 0),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('COMPLETED', 'PARTIAL_LEGACY')),
    gateway_txn_id TEXT,
    applied_rules_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS escalations (
    escalation_id TEXT PRIMARY KEY,
    operation_key TEXT NOT NULL UNIQUE,
    proposal_id TEXT REFERENCES proposals(proposal_id),
    order_id TEXT,
    reason_code TEXT NOT NULL,
    summary TEXT NOT NULL,
    state_snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    active_order_id TEXT,
    pending_intent TEXT,
    active_reason TEXT,
    intent_version INTEGER NOT NULL DEFAULT 0,
    state_version INTEGER NOT NULL DEFAULT 1,
    pending_proposal_id TEXT,
    active_trace_id TEXT,
    mentioned_order_ids_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    client_message_id TEXT UNIQUE,
    request_id TEXT,
    payload_fingerprint TEXT,
    status TEXT NOT NULL DEFAULT 'COMPLETED' CHECK (status IN ('PROCESSING', 'COMPLETED', 'FAILED')),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    trace_id TEXT,
    response_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    component TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    prev_hash TEXT NOT NULL DEFAULT '',
    event_hash TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS metrics_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    model TEXT NOT NULL,
    retrieval_mode TEXT NOT NULL,
    latency_ms INTEGER NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0.0,
    cost_inr REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

-- Critical business uniqueness guarantees enforced inside SQLite itself
CREATE UNIQUE INDEX IF NOT EXISTS one_refund_per_order
    ON refunds(order_id);

CREATE UNIQUE INDEX IF NOT EXISTS unique_refund_key
    ON refunds(idempotency_key);

CREATE UNIQUE INDEX IF NOT EXISTS unique_gateway_key
    ON gateway_txns(idempotency_key);

CREATE UNIQUE INDEX IF NOT EXISTS one_escalation_per_operation
    ON escalations(proposal_id)
    WHERE proposal_id IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS one_active_operation
    ON proposals(order_id)
    WHERE status IN ('PENDING', 'EXECUTING', 'ESCALATED');

CREATE UNIQUE INDEX IF NOT EXISTS one_pending_per_session
    ON proposals((1))
    WHERE status = 'PENDING';

CREATE INDEX IF NOT EXISTS idx_orders_account ON orders(account_id);
CREATE INDEX IF NOT EXISTS idx_events_trace ON events(trace_id, sequence);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_connection(db_path: Path, busy_timeout_ms: int = 5000) -> sqlite3.Connection:
    """Open a fresh, thread-local SQLite connection with strict FK & busy timeout."""
    conn = sqlite3.connect(
        str(db_path),
        timeout=busy_timeout_ms / 1000.0,
        isolation_level=None,  # Explicit transaction control (BEGIN / BEGIN IMMEDIATE)
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute(f"PRAGMA busy_timeout = {busy_timeout_ms};")
    return conn


@contextmanager
def transaction(
    db_path: Path, *, immediate: bool = False, busy_timeout_ms: int = 5000
) -> Iterator[sqlite3.Connection]:
    """Short, self-contained SQLite transaction context manager."""
    conn = open_connection(db_path, busy_timeout_ms=busy_timeout_ms)
    try:
        conn.execute("BEGIN IMMEDIATE;" if immediate else "BEGIN;")
        yield conn
        conn.execute("COMMIT;")
    except Exception:
        if conn.in_transaction:
            conn.execute("ROLLBACK;")
        raise
    finally:
        conn.close()


def init_schema(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = open_connection(db_path)
    try:
        conn.executescript(SCHEMA_SQL)
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
        if "prev_hash" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN prev_hash TEXT NOT NULL DEFAULT ''")
        if "event_hash" not in cols:
            conn.execute("ALTER TABLE events ADD COLUMN event_hash TEXT NOT NULL DEFAULT ''")
        now = utc_now_iso()
        conn.execute(
            """
            INSERT OR IGNORE INTO conversation_state (
                id, active_order_id, pending_intent, active_reason,
                intent_version, state_version, pending_proposal_id,
                mentioned_order_ids_json, updated_at
            ) VALUES (1, NULL, NULL, NULL, 0, 1, NULL, '[]', ?)
            """,
            (now,),
        )
    finally:
        conn.close()


GENESIS_HASH = "0" * 64


def _compute_event_hash(
    prev_hash: str,
    *,
    event_id: int,
    trace_id: str,
    sequence: int,
    event_type: str,
    component: str,
    status: str,
    attempt: int,
    elapsed_ms: int,
    duration_ms: int,
    details_json: str,
    created_at: str,
) -> str:
    """Compute canonical SHA-256 hash covering every persisted column including event_id."""
    import hashlib

    canonical = json.dumps(
        {
            "event_id": event_id,
            "trace_id": trace_id,
            "sequence": sequence,
            "event_type": event_type,
            "component": component,
            "status": status,
            "attempt": attempt,
            "elapsed_ms": elapsed_ms,
            "duration_ms": duration_ms,
            "details_json": details_json,
            "created_at": created_at,
        },
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode("utf-8")).hexdigest()


def append_event(
    conn: sqlite3.Connection,
    *,
    trace_id: str,
    sequence: int,
    event_type: str,
    component: str,
    status: str,
    attempt: int = 0,
    elapsed_ms: int = 0,
    duration_ms: int = 0,
    details: Optional[dict[str, Any]] = None,
) -> None:
    details_json = json.dumps(details or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    created_at = utc_now_iso()
    prev_row = conn.execute(
        "SELECT event_id, event_hash FROM events ORDER BY event_id DESC LIMIT 1"
    ).fetchone()
    next_id = (int(prev_row["event_id"]) + 1) if prev_row else 1
    prev_hash = prev_row["event_hash"] if (prev_row and prev_row["event_hash"]) else GENESIS_HASH
    event_hash = _compute_event_hash(
        prev_hash,
        event_id=next_id,
        trace_id=trace_id,
        sequence=sequence,
        event_type=event_type,
        component=component,
        status=status,
        attempt=attempt,
        elapsed_ms=elapsed_ms,
        duration_ms=duration_ms,
        details_json=details_json,
        created_at=created_at,
    )
    conn.execute(
        """
        INSERT INTO events (
            event_id, trace_id, sequence, event_type, component, status,
            attempt, elapsed_ms, duration_ms, details_json, created_at,
            prev_hash, event_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            next_id,
            trace_id,
            sequence,
            event_type,
            component,
            status,
            attempt,
            elapsed_ms,
            duration_ms,
            details_json,
            created_at,
            prev_hash,
            event_hash,
        ),
    )


def verify_event_chain(db_path: Path) -> dict[str, Any]:
    """Verify full-column SHA-256 chain integrity across all persisted trace events."""
    conn = open_connection(db_path)
    try:
        rows = conn.execute(
            """
            SELECT event_id, trace_id, sequence, event_type, component, status,
                   attempt, elapsed_ms, duration_ms, details_json, created_at,
                   prev_hash, event_hash
            FROM events ORDER BY event_id ASC
            """
        ).fetchall()
    finally:
        conn.close()
    expected_prev = GENESIS_HASH
    for idx, row in enumerate(rows, start=1):
        eid = int(row["event_id"])
        expected_hash = _compute_event_hash(
            expected_prev,
            event_id=eid,
            trace_id=row["trace_id"],
            sequence=int(row["sequence"]),
            event_type=row["event_type"],
            component=row["component"],
            status=row["status"],
            attempt=int(row["attempt"]),
            elapsed_ms=int(row["elapsed_ms"]),
            duration_ms=int(row["duration_ms"]),
            details_json=row["details_json"],
            created_at=row["created_at"],
        )
        if row["prev_hash"] != expected_prev or row["event_hash"] != expected_hash:
            return {
                "valid": False,
                "checked": idx,
                "head_hash": expected_prev,
                "failure_event_id": eid,
            }
        expected_prev = row["event_hash"]
    return {
        "valid": True,
        "checked": len(rows),
        "head_hash": expected_prev,
        "failure_event_id": None,
    }


def bump_state_version(conn: sqlite3.Connection) -> int:
    now = utc_now_iso()
    conn.execute(
        "UPDATE conversation_state SET state_version = state_version + 1, updated_at = ? WHERE id = 1",
        (now,),
    )
    row = conn.execute("SELECT state_version FROM conversation_state WHERE id = 1").fetchone()
    return int(row["state_version"])


class SandboxManager:
    """Manages isolated per-session SQLite sandboxes cloned from a seeded template DB."""

    def __init__(self, sessions_dir: Path, template_db: Path, seed_fn, ttl_seconds: int = 86400):
        self.sessions_dir = sessions_dir
        self.template_db = template_db
        self.seed_fn = seed_fn
        self.ttl_seconds = ttl_seconds
        self._lock = threading.RLock()
        self.sessions_dir.mkdir(parents=True, exist_ok=True)
        self._ensure_template()

    def _ensure_template(self) -> None:
        with self._lock:
            if not self.template_db.exists() or not self._compatible(self.template_db):
                tmp = self.template_db.with_suffix(".tmp.db")
                if tmp.exists():
                    tmp.unlink()
                init_schema(tmp)
                self.seed_fn(tmp)
                tmp.replace(self.template_db)

    @staticmethod
    def _compatible(path: Path) -> bool:
        with transaction(path) as conn:
            return conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION

    def create_session(self) -> tuple[str, Path]:
        with self._lock:
            self._ensure_template()
            self.cleanup_expired()
            session_id = f"sess_{secrets.token_urlsafe(18)}"
            db_path = self.sessions_dir / f"{session_id}.db"
            shutil.copyfile(self.template_db, db_path)
            os.utime(db_path, None)
            return session_id, db_path

    def get_session_db(self, session_id: str) -> Optional[Path]:
        if not session_id or not session_id.startswith("sess_") or Path(session_id).name != session_id:
            return None
        db_path = self.sessions_dir / f"{session_id}.db"
        with self._lock:
            try:
                if time.time() - db_path.stat().st_mtime >= self.ttl_seconds:
                    return None
                # These are disposable demo sandboxes. Never reopen an incompatible schema.
                if not self._compatible(db_path):
                    return None
                os.utime(db_path, None)
                return db_path
            except (OSError, sqlite3.Error):
                return None

    def cleanup_expired(self) -> int:
        removed = 0
        with self._lock:
            for path in self.sessions_dir.glob("sess_*.db"):
                try:
                    if time.time() - path.stat().st_mtime < self.ttl_seconds:
                        continue
                    # Don't unlink a live operation or a recovery candidate.
                    with transaction(path, immediate=True, busy_timeout_ms=0) as conn:
                        if conn.execute(
                            "SELECT 1 FROM proposals WHERE status='EXECUTING' "
                            "UNION ALL SELECT 1 FROM messages WHERE status='PROCESSING' LIMIT 1"
                        ).fetchone():
                            continue
                    path.unlink(missing_ok=True)
                    removed += 1
                except (OSError, sqlite3.Error):
                    continue
        return removed
