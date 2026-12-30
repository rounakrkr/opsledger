"""Transactional approval workflow, atomic idempotency, Chaos gateway simulator, and saga recovery.

Implements four short SQLite transactions (never holding a DB write lock across retry sleeps):
  Tx 1: Atomic BEGIN IMMEDIATE claim + frozen-snapshot verification (409 PROPOSAL_STALE on drift)
  Tx 2: Independent shipment cancellation commit (if planned)
  Tx 3: Simulated payment gateway (separate tx) with bounded retries, backoff & key reconciliation
  Tx 4: Atomic finalization (single refund row OR durable escalation ticket)
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from app.config import Settings, format_inr
from app.db import append_event, bump_state_version, open_connection, transaction, utc_now_iso
from app.policy import evaluate_order, fetch_order_bundle
from app.schemas import ApprovalResponse, PolicyDecision, ProposalSummary


class ProposalConflictError(Exception):
    """Raised when an approval/rejection cannot proceed (HTTP 409)."""

    def __init__(self, code: str, message: str, http_status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status


class GatewayError(Exception):
    def __init__(self, status_code: int, message: str, *, ambiguous: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.ambiguous = ambiguous


def compute_fingerprint(
    order_id: str, refund_paise: int, currency: str, planned_actions: list[str]
) -> str:
    canonical = f"{order_id}|{refund_paise}|{currency}|{'+'.join(planned_actions)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


def _parse_utc(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def proposal_summary(row: sqlite3.Row) -> ProposalSummary:
    return ProposalSummary(
        id=row["proposal_id"],
        chat_trace_id=row["chat_trace_id"],
        approval_trace_id=row["approval_trace_id"],
        attempts=row["attempts"],
        order_id=row["order_id"],
        reason=row["reason"],
        status=row["status"],
        execution_phase=row["execution_phase"],
        outcome_code=row["outcome_code"],
        currency=row["currency"],
        gross_paise=int(row["gross_paise"]),
        fee_paise=int(row["fee_paise"]),
        shipping_refund_paise=int(row["shipping_refund_paise"]),
        refund_paise=int(row["refund_paise"]),
        idempotency_key=row["idempotency_key"],
        actions=json.loads(row["planned_actions_json"]),
        applied_rules=json.loads(row["applied_rules_json"]),
        overridden_rules=json.loads(row["overridden_rules_json"]),
        requires_approval=(row["status"] == "PENDING"),
        chaos_mode=bool(row["chaos_mode"]),
        created_at=row["created_at"],
        expires_at=row["expires_at"],
    )


def supersede_pending_proposals(
    conn: sqlite3.Connection, *, trace_id: Optional[str] = None, seq: int = 0
) -> int:
    """Immediately mark all PENDING proposals in this session as SUPERSEDED."""
    now = utc_now_iso()
    cur = conn.execute(
        "UPDATE proposals SET status = 'SUPERSEDED', outcome_code = 'SUPERSEDED_BY_NEW_INTENT', updated_at = ? "
        "WHERE status = 'PENDING'",
        (now,),
    )
    conn.execute("UPDATE conversation_state SET pending_proposal_id = NULL, updated_at = ? WHERE id = 1", (now,))
    if cur.rowcount > 0 and trace_id:
        append_event(
            conn,
            trace_id=trace_id,
            sequence=seq,
            event_type="PROPOSAL_SUPERSEDED",
            component="execution",
            status="SUPERSEDED",
            details={"count": cur.rowcount},
        )
    return cur.rowcount


def require_current_turn(conn: sqlite3.Connection, order_id: Optional[str], intent_version: int,
                         turn_id: Optional[str] = None) -> sqlite3.Row:
    current = conn.execute("SELECT * FROM conversation_state WHERE id=1").fetchone()
    if (current["intent_version"] != intent_version or current["active_order_id"] != order_id
            or (turn_id is not None and current["active_trace_id"] != turn_id)):
        raise ProposalConflictError("STALE_AGENT_TURN", "The request changed while processing this turn.")
    return current


def create_proposal(
    db_path: Path,
    decision: PolicyDecision,
    *,
    chaos_mode: bool,
    intent_version: int,
    settings: Settings,
    trace_id: str,
    seq: int = 10,
    turn_id: Optional[str] = None,
) -> ProposalSummary:
    """Freeze an immutable PENDING refund proposal; never mutates refunds/shipments."""
    if decision.decision != "ELIGIBLE":
        raise ProposalConflictError(
            "NOT_ELIGIBLE",
            f"Cannot stage refund proposal for non-eligible decision: {decision.outcome_code}",
        )

    idempotency_key = f"refund:{decision.order_id}"
    fingerprint = compute_fingerprint(
        decision.order_id, decision.refund_paise, decision.currency, decision.planned_actions
    )
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_iso = (now_dt + timedelta(seconds=settings.proposal_ttl_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    proposal_id = f"PROP-{secrets.token_hex(4).upper()}"

    with transaction(db_path, immediate=True) as conn:
        current = require_current_turn(conn, decision.order_id, intent_version, turn_id)
        if current["active_reason"] and current["active_reason"] != decision.reason_requested:
            raise ProposalConflictError("STALE_AGENT_TURN", "Refund reason changed.")
        order_row = conn.execute(
            "SELECT version, status FROM orders WHERE order_id = ?", (decision.order_id,)
        ).fetchone()
        if order_row is None:
            raise ProposalConflictError("ORDER_NOT_FOUND", f"Order {decision.order_id} not found.", 404)

        active_block = conn.execute(
            "SELECT proposal_id, status, outcome_code FROM proposals "
            "WHERE order_id = ? AND status IN ('EXECUTING', 'ESCALATED') LIMIT 1",
            (decision.order_id,),
        ).fetchone()
        if active_block is not None:
            raise ProposalConflictError(
                "ACTIVE_OPERATION_EXISTS",
                f"Order {decision.order_id} already has an operation in status {active_block['status']} "
                f"({active_block['proposal_id']}).",
            )

        live = evaluate_order(conn, decision.order_id, decision.reason_requested,
                              as_of=settings.app_today, policy_version=settings.policy_version)
        if live != decision:
            raise ProposalConflictError("PROPOSAL_STALE", "Eligibility changed before staging.")
        supersede_pending_proposals(conn, trace_id=trace_id, seq=seq)

        conn.execute(
            """
            INSERT INTO proposals (
                proposal_id, order_id, reason, intent_version, order_version, policy_version,
                gross_paise, fee_paise, shipping_refund_paise, refund_paise, currency,
                planned_actions_json, applied_rules_json, overridden_rules_json,
                chaos_mode, idempotency_key, request_fingerprint,
                status, execution_phase, outcome_code, attempts,
                execution_token, execution_started_at, created_at, expires_at, updated_at, chat_trace_id
            ) VALUES (
                ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?,
                ?, ?, ?,
                'PENDING', 'NOT_STARTED', NULL, 0,
                NULL, NULL, ?, ?, ?, ?
            )
            """,
            (
                proposal_id,
                decision.order_id,
                decision.reason_requested,
                intent_version,
                int(order_row["version"]),
                decision.policy_version,
                decision.merchandise_paise,
                decision.fee_paise,
                decision.shipping_refund_paise,
                decision.refund_paise,
                decision.currency,
                json.dumps(decision.planned_actions),
                json.dumps(decision.applied_rules),
                json.dumps(decision.overridden_rules),
                1 if chaos_mode else 0,
                idempotency_key,
                fingerprint,
                now_iso,
                expires_iso,
                now_iso,
                trace_id,
            ),
        )
        conn.execute(
            "UPDATE conversation_state SET pending_proposal_id = ?, active_reason = ?, updated_at = ? WHERE id = 1",
            (proposal_id, decision.reason_requested, now_iso),
        )
        bump_state_version(conn)
        append_event(
            conn,
            trace_id=trace_id,
            sequence=seq + 1,
            event_type="PROPOSAL_CREATED",
            component="execution",
            status="PENDING",
            details={
                "proposal_id": proposal_id,
                "order_id": decision.order_id,
                "refund_paise": decision.refund_paise,
                "idempotency_key": idempotency_key,
                "actions": decision.planned_actions,
                "chaos_mode": chaos_mode,
            },
        )
        row = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
        return proposal_summary(row)


def reject_proposal(db_path: Path, proposal_id: str, *, trace_id: str) -> ProposalSummary:
    """Explicitly reject a PENDING proposal (409 if already executing/terminal)."""
    with transaction(db_path, immediate=True) as conn:
        row = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
        if row is None:
            raise ProposalConflictError("PROPOSAL_NOT_FOUND", f"Proposal {proposal_id} not found.", 404)
        if row["status"] != "PENDING":
            raise ProposalConflictError(
                "CANNOT_REJECT",
                f"Proposal {proposal_id} is in status {row['status']} and cannot be rejected.",
            )
        now = utc_now_iso()
        conn.execute(
            "UPDATE proposals SET status = 'REJECTED', outcome_code = 'USER_REJECTED', updated_at = ? "
            "WHERE proposal_id = ? AND status = 'PENDING'",
            (now, proposal_id),
        )
        conn.execute(
            "UPDATE conversation_state SET pending_proposal_id = NULL, updated_at = ? "
            "WHERE id = 1 AND pending_proposal_id = ?",
            (now, proposal_id),
        )
        bump_state_version(conn)
        append_event(
            conn,
            trace_id=trace_id,
            sequence=1,
            event_type="PROPOSAL_REJECTED",
            component="execution",
            status="REJECTED",
            details={"proposal_id": proposal_id, "order_id": row["order_id"]},
        )
        updated = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
        return proposal_summary(updated)


def create_manual_escalation(
    db_path: Path,
    *,
    topic: str,
    reason_code: str,
    order_id: Optional[str] = None,
    trace_id: str,
    operation_key: Optional[str] = None,
) -> dict[str, Any]:
    """Create a durable, idempotent manual escalation ticket (non-null UNIQUE operation_key)."""
    norm_key = operation_key or (
        f"manual:{order_id or 'general'}:{reason_code}:{hashlib.sha256(topic.strip().lower().encode('utf-8')).hexdigest()[:16]}"
    )
    esc_id = f"ESC-{secrets.token_hex(4).upper()}"
    now = utc_now_iso()
    snapshot = {"topic": topic, "order_id": order_id, "reason_code": reason_code, "operation_key": norm_key}
    with transaction(db_path, immediate=True) as conn:
        existing = conn.execute(
            "SELECT * FROM escalations WHERE operation_key=? OR "
            "(order_id=? AND (proposal_id IS NOT NULL OR reason_code=?)) "
            "ORDER BY proposal_id IS NOT NULL DESC LIMIT 1", (norm_key, order_id, reason_code)
        ).fetchone()
        if existing is not None:
            st = conn.execute("SELECT state_version FROM conversation_state WHERE id = 1").fetchone()
            return {
                "escalation_id": existing["escalation_id"],
                "proposal_id": existing["proposal_id"],
                "order_id": existing["order_id"],
                "reason_code": existing["reason_code"],
                "summary": existing["summary"],
                "state_version": int(st["state_version"]) if st else 1,
                "created_at": existing["created_at"],
                "replayed": True,
            }
        conn.execute(
            """
            INSERT INTO escalations (
                escalation_id, operation_key, proposal_id, order_id, reason_code,
                summary, state_snapshot_json, created_at
            ) VALUES (?, ?, NULL, ?, ?, ?, ?, ?)
            """,
            (esc_id, norm_key, order_id, reason_code, topic, json.dumps(snapshot), now),
        )
        state_version = bump_state_version(conn)
        append_event(
            conn,
            trace_id=trace_id,
            sequence=1,
            event_type="ESCALATION_CREATED",
            component="execution",
            status="ESCALATED",
            details={"escalation_id": esc_id, "order_id": order_id, "reason_code": reason_code, "operation_key": norm_key},
        )
    return {
        "escalation_id": esc_id,
        "order_id": order_id,
        "reason_code": reason_code,
        "summary": topic,
        "state_version": state_version,
        "created_at": now,
        "replayed": False,
    }


def _gateway_receipt(conn: sqlite3.Connection, key: str, fingerprint: str) -> Optional[dict[str, Any]]:
    row = conn.execute("SELECT * FROM gateway_txns WHERE idempotency_key=?", (key,)).fetchone()
    if row is None:
        return None
    if row["request_fingerprint"] != fingerprint:
        raise ProposalConflictError("IDEMPOTENCY_CONFLICT", "Payment parameters differ from prior commit.")
    return dict(row)


def _invoke_simulated_gateway(
    db_path: Path,
    *,
    order_id: str,
    amount_paise: int,
    currency: str,
    idempotency_key: str,
    request_fingerprint: str,
    chaos_mode: bool,
    chaos_scenario: str,
    proposal_id: str,
    execution_token: str,
    attempt: int,
) -> dict[str, Any]:
    """Simulated external payment gateway executing in its own independent SQLite transaction."""
    txn_id = f"GW-{secrets.token_hex(4).upper()}"
    with transaction(db_path, immediate=True) as gw_conn:
        # The simulator shares SQLite with the lease table. Check ownership under
        # the very same lock that commits the payment, even on the last attempt.
        owner = gw_conn.execute(
            "SELECT 1 FROM proposals WHERE proposal_id=? AND status='EXECUTING' "
            "AND execution_phase='REFUND_IN_PROGRESS' "
            "AND execution_token=? AND idempotency_key=? AND request_fingerprint=? "
            "AND order_id=? AND refund_paise=? AND currency=? AND attempts=?",
            (proposal_id, execution_token, idempotency_key, request_fingerprint,
             order_id, amount_paise, currency, attempt),
        ).fetchone()
        if not owner:
            raise ProposalConflictError("EXECUTION_RECLAIMED", "Another worker owns this operation.")
        existing = _gateway_receipt(gw_conn, idempotency_key, request_fingerprint)
        if existing:
            return existing
        if chaos_mode and chaos_scenario == "TEMP_503" and attempt < 3:
            raise GatewayError(503, f"Simulated payment gateway HTTP 503 (attempt {attempt})")
        if chaos_mode and chaos_scenario == "CANCEL_SHIP_TIMEOUT_REFUND":
            raise GatewayError(504, f"Simulated payment gateway HTTP 504 timeout (attempt {attempt})", ambiguous=True)
        gw_conn.execute(
            "INSERT INTO gateway_txns (gateway_txn_id, idempotency_key, request_fingerprint, "
            "order_id, amount_paise, currency, status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'COMMITTED', ?)",
            (txn_id, idempotency_key, request_fingerprint, order_id, amount_paise, currency, utc_now_iso()),
        )
        committed = {"gateway_txn_id": txn_id}

    # Simulate "payment committed at gateway, HTTP ACK lost in flight" on attempt 1!
    if chaos_mode and chaos_scenario == "LOST_ACK" and attempt == 1:
        raise GatewayError(
            504,
            "Simulated lost gateway acknowledgement after payment commit (attempt 1)",
            ambiguous=True,
        )

    return committed


def _build_existing_response(
    db_path: Path, proposal: sqlite3.Row, *, trace_id: str, replayed: bool
) -> ApprovalResponse:
    conn = open_connection(db_path)
    try:
        ref = conn.execute(
            "SELECT * FROM refunds WHERE proposal_id = ? OR order_id = ? LIMIT 1",
            (proposal["proposal_id"], proposal["order_id"]),
        ).fetchone()
        esc = conn.execute(
            "SELECT * FROM escalations WHERE proposal_id = ? LIMIT 1",
            (proposal["proposal_id"],),
        ).fetchone()
        ship = conn.execute(
            "SELECT shipment_status FROM shipments WHERE order_id = ?",
            (proposal["order_id"],),
        ).fetchone()
        st = conn.execute("SELECT state_version FROM conversation_state WHERE id = 1").fetchone()
    finally:
        conn.close()

    status = proposal["status"]
    if status == "SUCCEEDED" and ref is not None:
        msg = (
            f"Refund {ref['refund_id']} for {proposal['order_id']} "
            f"({format_inr(int(ref['amount_paise']))}) is already completed (idempotent replay)."
        )
        refund_status = "COMPLETED"
    elif status == "ESCALATED" and esc is not None:
        msg = esc["summary"]
        refund_status = "UNCONFIRMED"
    else:
        msg = f"Proposal {proposal['proposal_id']} is currently {status}."
        refund_status = "IN_PROGRESS"

    return ApprovalResponse(
        proposal_id=proposal["proposal_id"],
        order_id=proposal["order_id"],
        status=status,
        execution_phase=proposal["execution_phase"],
        outcome_code=proposal["outcome_code"] or status,
        message=msg,
        shipment_status=ship["shipment_status"] if ship else None,
        refund_status=refund_status,
        refund_id=ref["refund_id"] if ref else None,
        gateway_txn_id=ref["gateway_txn_id"] if ref else None,
        refund_paise=int(ref["amount_paise"]) if ref else 0,
        idempotency_key=proposal["idempotency_key"],
        escalation_id=esc["escalation_id"] if esc else None,
        attempts=int(proposal["attempts"]),
        replayed=replayed,
        trace_id=trace_id,
        chat_trace_id=proposal["chat_trace_id"], approval_trace_id=proposal["approval_trace_id"],
        state_version=int(st["state_version"]) if st else 1,
    )


def approve_proposal(
    db_path: Path,
    proposal_id: str,
    *,
    settings: Settings,
    trace_id: str,
    sleep_fn: Callable[[float], None] = time.sleep,
    simulate_interrupt_after_cancel: bool = False,
    simulate_interrupt_after_gateway: bool = False,
    before_gateway_hook: Optional[Callable[[str], None]] = None,
) -> tuple[ApprovalResponse, int]:
    """Execute an explicitly approved proposal using 4 short transactions.

    Returns (ApprovalResponse, http_status_code) where http_status_code is 200 or 202.
    """
    t0 = time.perf_counter()
    seq = 0

    def next_seq() -> int:
        nonlocal seq
        seq += 1
        return seq

    def elapsed_ms() -> int:
        return int((time.perf_counter() - t0) * 1000)

    execution_token = f"tok_{secrets.token_hex(6)}"

    # ==================================================================
    # TRANSACTION 1: Atomic Claim & Frozen-Snapshot Recheck
    # ==================================================================
    conflict_to_raise: Optional[ProposalConflictError] = None
    with transaction(db_path, immediate=True) as conn:
        prop = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if prop is None:
            raise ProposalConflictError("PROPOSAL_NOT_FOUND", f"Proposal {proposal_id} not found.", 404)

        status = prop["status"]
        if status in ("SUCCEEDED", "ESCALATED"):
            append_event(
                conn,
                trace_id=trace_id,
                sequence=next_seq(),
                event_type="APPROVAL_REPLAYED",
                component="execution",
                status=status,
                elapsed_ms=elapsed_ms(),
                details={"proposal_id": proposal_id, "idempotency_key": prop["idempotency_key"]},
            )
            return _build_existing_response(db_path, prop, trace_id=trace_id, replayed=True), 200

        if status in ("SUPERSEDED", "REJECTED", "EXPIRED", "FAILED"):
            raise ProposalConflictError(
                f"PROPOSAL_{status}",
                f"Proposal {proposal_id} is {status} and can no longer be approved.",
            )

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

        if status == "EXECUTING":
            started_dt = _parse_utc(prop["execution_started_at"]) if prop["execution_started_at"] else now_dt
            lease_age = (now_dt - started_dt).total_seconds()
            if lease_age < settings.execution_lease_seconds:
                # Active execution still holds the lease -> 202 Accepted idempotent status
                return _build_existing_response(db_path, prop, trace_id=trace_id, replayed=True), 202
            # Lease expired -> guarded crash recovery resuming from saved execution_phase!
            res = conn.execute(
                """
                UPDATE proposals
                SET execution_token = ?, execution_started_at = ?, updated_at = ?
                WHERE proposal_id = ? AND status = 'EXECUTING' AND execution_token = ?
                """,
                (execution_token, now_iso, now_iso, proposal_id, prop["execution_token"]),
            )
            if res.rowcount != 1:
                return _build_existing_response(db_path, prop, trace_id=trace_id, replayed=True), 202
            current_phase = prop["execution_phase"]
            append_event(
                conn,
                trace_id=trace_id,
                sequence=next_seq(),
                event_type="EXECUTION_RECLAIMED",
                component="execution",
                status="RECOVERING",
                elapsed_ms=elapsed_ms(),
                details={"proposal_id": proposal_id, "resumed_from_phase": current_phase},
            )
        else:
            # status == 'PENDING' -> check expiry, intent_version, and frozen snapshot drift
            if conn.execute(
                "SELECT 1 FROM messages WHERE trace_id=? AND status='PROCESSING'",
                (prop["chat_trace_id"],),
            ).fetchone():
                raise ProposalConflictError("TURN_IN_PROGRESS", "Wait for the chat response before approval.")
            if now_dt > _parse_utc(prop["expires_at"]):
                conn.execute(
                    "UPDATE proposals SET status = 'EXPIRED', outcome_code = 'PROPOSAL_EXPIRED', updated_at = ? "
                    "WHERE proposal_id = ? AND status = 'PENDING'",
                    (now_iso, proposal_id),
                )
                conflict_to_raise = ProposalConflictError(
                    "PROPOSAL_EXPIRED",
                    f"Proposal {proposal_id} expired at {prop['expires_at']}. Request a fresh proposal.",
                )
            else:
                conv = conn.execute("SELECT intent_version, active_order_id, active_reason, pending_proposal_id FROM conversation_state WHERE id = 1").fetchone()
                if (prop["intent_version"] != conv["intent_version"]
                        or prop["order_id"] != conv["active_order_id"]
                        or prop["reason"] != conv["active_reason"]
                        or proposal_id != conv["pending_proposal_id"]):
                    conn.execute(
                        "UPDATE proposals SET status = 'SUPERSEDED', outcome_code = 'INTENT_CHANGED', updated_at = ? "
                        "WHERE proposal_id = ? AND status = 'PENDING'",
                        (now_iso, proposal_id),
                    )
                    conflict_to_raise = ProposalConflictError(
                        "PROPOSAL_STALE",
                        "Conversation intent changed after this proposal was created. Please review a new proposal.",
                    )
                else:
                    live_bundle = fetch_order_bundle(conn, prop["order_id"])
                    if live_bundle is None:
                        raise ProposalConflictError("ORDER_NOT_FOUND", "Order no longer exists.", 404)

                    live_decision = evaluate_order(
                        conn,
                        prop["order_id"],
                        prop["reason"],
                        as_of=settings.app_today,
                        policy_version=settings.policy_version,
                    )
                    snapshot_changed = (
                        live_decision is None
                        or live_decision.decision != "ELIGIBLE"
                        or int(live_bundle["version"]) != int(prop["order_version"])
                        or live_decision.policy_version != prop["policy_version"]
                        or live_decision.currency != prop["currency"]
                        or live_decision.merchandise_paise != prop["gross_paise"]
                        or live_decision.applied_rules != json.loads(prop["applied_rules_json"])
                        or live_decision.refund_paise != int(prop["refund_paise"])
                        or live_decision.fee_paise != int(prop["fee_paise"])
                        or live_decision.shipping_refund_paise != int(prop["shipping_refund_paise"])
                        or live_decision.planned_actions != json.loads(prop["planned_actions_json"])
                    )
                    if snapshot_changed:
                        conn.execute(
                            "UPDATE proposals SET status = 'SUPERSEDED', outcome_code = 'PROPOSAL_STALE', updated_at = ? "
                            "WHERE proposal_id = ? AND status = 'PENDING'",
                            (now_iso, proposal_id),
                        )
                        conn.execute(
                            "UPDATE conversation_state SET pending_proposal_id = NULL, updated_at = ? "
                            "WHERE id = 1 AND pending_proposal_id = ?",
                            (now_iso, proposal_id),
                        )
                        append_event(
                            conn,
                            trace_id=trace_id,
                            sequence=next_seq(),
                            event_type="PROPOSAL_STALE_REJECTED",
                            component="execution",
                            status="CONFLICT",
                            elapsed_ms=elapsed_ms(),
                            details={
                                "proposal_id": proposal_id,
                                "frozen_refund_paise": int(prop["refund_paise"]),
                                "live_decision": live_decision.decision if live_decision else None,
                                "live_refund_paise": live_decision.refund_paise if live_decision else None,
                            },
                        )
                        conflict_to_raise = ProposalConflictError(
                            "PROPOSAL_STALE",
                            "Order state or eligibility changed since this proposal was generated. Please review a new proposal.",
                        )
                    else:
                        res = conn.execute(
                            """
                            UPDATE proposals
                            SET status = 'EXECUTING',
                                execution_phase = 'APPROVED',
                                execution_token = ?,
                                execution_started_at = ?,
                                updated_at = ?
                            WHERE proposal_id = ? AND status = 'PENDING'
                            """,
                            (execution_token, now_iso, now_iso, proposal_id),
                        )
                        if res.rowcount != 1:
                            latest = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
                            return _build_existing_response(db_path, latest, trace_id=trace_id, replayed=True), 202
                        current_phase = "APPROVED"
                        append_event(
                            conn,
                            trace_id=trace_id,
                            sequence=next_seq(),
                            event_type="HUMAN_APPROVAL_CLAIMED",
                            component="execution",
                            status="EXECUTING",
                            elapsed_ms=elapsed_ms(),
                            details={
                                "proposal_id": proposal_id,
                                "order_id": prop["order_id"],
                                "idempotency_key": prop["idempotency_key"],
                                "refund_paise": int(prop["refund_paise"]),
                            },
                        )

        if conflict_to_raise is not None:
            conn.execute("UPDATE conversation_state SET pending_proposal_id=NULL WHERE pending_proposal_id=?", (proposal_id,))
            bump_state_version(conn)
        else:
            conn.execute("UPDATE proposals SET approval_trace_id=? WHERE proposal_id=?", (trace_id, proposal_id))
            conn.execute("UPDATE conversation_state SET pending_proposal_id=NULL WHERE pending_proposal_id=?", (proposal_id,))
            bump_state_version(conn)
            # Capture immutable execution context before closing Tx 1
            order_id = prop["order_id"]
            reason = prop["reason"]
            refund_paise = int(prop["refund_paise"])
            fee_paise = int(prop["fee_paise"])
            shipping_refund_paise = int(prop["shipping_refund_paise"])
            currency = prop["currency"]
            idempotency_key = prop["idempotency_key"]
            request_fingerprint = prop["request_fingerprint"]
            planned_actions = json.loads(prop["planned_actions_json"])
            applied_rules_json = prop["applied_rules_json"]
            chaos_mode = bool(prop["chaos_mode"])
            prior_attempts = int(prop["attempts"])
            order_row = conn.execute(
                "SELECT chaos_scenario FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
            chaos_scenario = order_row["chaos_scenario"]

    if conflict_to_raise is not None:
        raise conflict_to_raise

    # ==================================================================
    # TRANSACTION 2: Independent Shipment Cancellation (if compound action)
    # ==================================================================
    shipment_cancelled = "CANCEL_SHIPMENT" in planned_actions and current_phase in (
        "SHIPMENT_CANCELLED", "REFUND_IN_PROGRESS", "RECONCILING", "FINISHED"
    )
    if "CANCEL_SHIPMENT" in planned_actions and not shipment_cancelled:
        step_t0 = time.perf_counter()
        with transaction(db_path, immediate=True) as conn:
            # Verify execution_token ownership BEFORE mutating shipment!
            owner = conn.execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
            if owner["execution_token"] != execution_token or owner["status"] != "EXECUTING":
                return _build_existing_response(db_path, owner, trace_id=trace_id, replayed=True), 200
            now_iso = utc_now_iso()
            changed = conn.execute(
                "UPDATE shipments SET shipment_status='CANCELLED', cancelled_at=? "
                "WHERE order_id=? AND shipment_status IN ('PENDING','PACKED') "
                "AND EXISTS (SELECT 1 FROM orders WHERE order_id=? AND status IN ('PROCESSING','PACKED'))",
                (now_iso, order_id, order_id),
            )
            if changed.rowcount != 1:
                conn.execute(
                    "UPDATE proposals SET status='FAILED', outcome_code='SHIPMENT_NOT_CANCELLABLE', "
                    "execution_phase='FINISHED', updated_at=? WHERE proposal_id=?",
                    (now_iso, proposal_id),
                )
                conflict_to_raise = ProposalConflictError("PROPOSAL_STALE", "Shipment is no longer cancellable.")
            else:
                conn.execute(
                    "UPDATE orders SET status = 'CANCELLED', version = version + 1 WHERE order_id = ?",
                    (order_id,),
                )
                conn.execute(
                    "UPDATE proposals SET execution_phase = 'SHIPMENT_CANCELLED', updated_at = ? "
                    "WHERE proposal_id = ? AND execution_token = ?",
                    (now_iso, proposal_id, execution_token),
                )
                append_event(
                    conn,
                    trace_id=trace_id,
                    sequence=next_seq(),
                    event_type="SHIPMENT_CANCELLED",
                    component="shipment_service",
                    status="SUCCESS",
                    elapsed_ms=elapsed_ms(),
                    duration_ms=int((time.perf_counter() - step_t0) * 1000),
                    details={"order_id": order_id, "shipment_status": "CANCELLED"},
                )
            bump_state_version(conn)
        if conflict_to_raise:
            raise conflict_to_raise
        shipment_cancelled = True
        if simulate_interrupt_after_cancel:
            raise RuntimeError("Simulated process crash immediately after shipment cancellation commit")

    # ==================================================================
    # TRANSACTION 3: Payment Gateway Execution + Bounded Retries + Reconcile
    # (No SQLite write lock held across backoff sleeps; fenced by execution_token!)
    # ==================================================================
    if before_gateway_hook is not None:
        before_gateway_hook(execution_token)

    committed_txn: Optional[dict[str, Any]] = None
    last_error: Optional[GatewayError] = None
    attempts_done = prior_attempts

    while attempts_done < settings.max_gateway_attempts:
        # Fencing check BEFORE any reconciliation or gateway attempt!
        with transaction(db_path, immediate=True) as conn:
            owner = conn.execute(
                "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
            ).fetchone()
            if owner["execution_token"] != execution_token or owner["status"] != "EXECUTING":
                return _build_existing_response(db_path, owner, trace_id=trace_id, replayed=True), 200

            reconciled = _gateway_receipt(conn, idempotency_key, request_fingerprint)
        if reconciled is not None:
            committed_txn = reconciled
            with transaction(db_path, immediate=True) as conn:
                upd = conn.execute(
                    "UPDATE proposals SET execution_phase = 'RECONCILING', updated_at = ? "
                    "WHERE proposal_id = ? AND execution_token = ? AND status = 'EXECUTING'",
                    (utc_now_iso(), proposal_id, execution_token),
                )
                if upd.rowcount != 1:
                    latest = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
                    return _build_existing_response(db_path, latest, trace_id=trace_id, replayed=True), 200
                append_event(
                    conn,
                    trace_id=trace_id,
                    sequence=next_seq(),
                    event_type="GATEWAY_RECONCILED",
                    component="refund_gateway",
                    status="SUCCESS",
                    attempt=attempts_done,
                    elapsed_ms=elapsed_ms(),
                    details={
                        "gateway_txn_id": reconciled["gateway_txn_id"],
                        "idempotency_key": idempotency_key,
                        "note": "Discovered existing committed gateway transaction; avoided duplicate charge.",
                    },
                )
            break

        attempts_done += 1
        with transaction(db_path, immediate=True) as conn:
            upd = conn.execute(
                "UPDATE proposals SET execution_phase = 'REFUND_IN_PROGRESS', attempts = ?, updated_at = ? "
                "WHERE proposal_id = ? AND execution_token = ? AND status = 'EXECUTING'",
                (attempts_done, utc_now_iso(), proposal_id, execution_token),
            )
            if upd.rowcount != 1:
                latest = conn.execute("SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)).fetchone()
                return _build_existing_response(db_path, latest, trace_id=trace_id, replayed=True), 200

        step_t0 = time.perf_counter()
        try:
            committed_txn = _invoke_simulated_gateway(
                db_path,
                order_id=order_id,
                amount_paise=refund_paise,
                currency=currency,
                idempotency_key=idempotency_key,
                request_fingerprint=request_fingerprint,
                chaos_mode=chaos_mode,
                chaos_scenario=chaos_scenario,
                proposal_id=proposal_id, execution_token=execution_token,
                attempt=attempts_done,
            )
            with transaction(db_path, immediate=True) as conn:
                append_event(
                    conn,
                    trace_id=trace_id,
                    sequence=next_seq(),
                    event_type="GATEWAY_ATTEMPT",
                    component="refund_gateway",
                    status="SUCCESS",
                    attempt=attempts_done,
                    elapsed_ms=elapsed_ms(),
                    duration_ms=int((time.perf_counter() - step_t0) * 1000),
                    details={
                        "gateway_txn_id": committed_txn["gateway_txn_id"],
                        "idempotency_key": idempotency_key,
                        "http_status": 200,
                    },
                )
            if simulate_interrupt_after_gateway:
                raise RuntimeError("Simulated process crash after gateway commit before local refund write")
            break
        except GatewayError as exc:
            last_error = exc
            backoff_ms = (
                settings.gateway_backoff_ms[min(attempts_done - 1, len(settings.gateway_backoff_ms) - 1)]
                if attempts_done < settings.max_gateway_attempts
                else 0
            )
            with transaction(db_path, immediate=True) as conn:
                append_event(
                    conn,
                    trace_id=trace_id,
                    sequence=next_seq(),
                    event_type="GATEWAY_RETRY" if backoff_ms > 0 else "GATEWAY_EXHAUSTED",
                    component="refund_gateway",
                    status="RETRYING" if backoff_ms > 0 else "FAILED",
                    attempt=attempts_done,
                    elapsed_ms=elapsed_ms(),
                    duration_ms=int((time.perf_counter() - step_t0) * 1000),
                    details={
                        "http_status": exc.status_code,
                        "error": exc.message,
                        "ambiguous": exc.ambiguous,
                        "backoff_ms": backoff_ms,
                        "idempotency_key": idempotency_key,
                    },
                )
            if backoff_ms > 0:
                sleep_fn(backoff_ms / 1000.0)

    # ==================================================================
    # TRANSACTION 4: Atomic Finalization (Refund OR Escalation)
    # ==================================================================
    with transaction(db_path, immediate=True) as conn:
        live_prop = conn.execute(
            "SELECT * FROM proposals WHERE proposal_id = ?", (proposal_id,)
        ).fetchone()
        if live_prop["execution_token"] != execution_token or live_prop["status"] != "EXECUTING":
            # Another recovery worker already took over and finalized this operation
            return _build_existing_response(db_path, live_prop, trace_id=trace_id, replayed=True), 200

        now_iso = utc_now_iso()
        ship = conn.execute(
            "SELECT shipment_status FROM shipments WHERE order_id = ?", (order_id,)
        ).fetchone()
        ship_status = ship["shipment_status"] if ship else None

        shipment_cancelled = "CANCEL_SHIPMENT" in planned_actions and ship_status == "CANCELLED"
        # Re-read under the same lock as finalization, including after retry exhaustion.
        committed_txn = _gateway_receipt(conn, idempotency_key, request_fingerprint)
        if committed_txn is not None:
            refund_id = f"REF-{secrets.token_hex(4).upper()}"
            conn.execute(
                """
                INSERT INTO refunds (
                    refund_id, order_id, idempotency_key, proposal_id,
                    amount_paise, restocking_fee_paise, shipping_refund_paise,
                    reason, status, gateway_txn_id, applied_rules_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'COMPLETED', ?, ?, ?)
                """,
                (
                    refund_id,
                    order_id,
                    idempotency_key,
                    proposal_id,
                    refund_paise,
                    fee_paise,
                    shipping_refund_paise,
                    reason,
                    committed_txn["gateway_txn_id"],
                    applied_rules_json,
                    now_iso,
                ),
            )
            conn.execute(
                "UPDATE accounts SET refund_count_90d=refund_count_90d+1 "
                "WHERE account_id=(SELECT account_id FROM orders WHERE order_id=?)",
                (order_id,),
            )
            conn.execute(
                "UPDATE orders SET status = 'REFUNDED', version = version + 1 WHERE order_id = ?",
                (order_id,),
            )
            conn.execute(
                """
                UPDATE proposals
                SET status = 'SUCCEEDED',
                    execution_phase = 'FINISHED',
                    outcome_code = 'REFUND_COMPLETED',
                    attempts = ?,
                    updated_at = ?
                WHERE proposal_id = ? AND execution_token = ?
                """,
                (attempts_done, now_iso, proposal_id, execution_token),
            )
            conn.execute(
                "UPDATE conversation_state SET pending_proposal_id = NULL, updated_at = ? "
                "WHERE id = 1 AND pending_proposal_id = ?",
                (now_iso, proposal_id),
            )
            state_version = bump_state_version(conn)
            append_event(
                conn,
                trace_id=trace_id,
                sequence=next_seq(),
                event_type="REFUND_RECORDED",
                component="execution",
                status="SUCCEEDED",
                attempt=attempts_done,
                elapsed_ms=elapsed_ms(),
                details={
                    "refund_id": refund_id,
                    "gateway_txn_id": committed_txn["gateway_txn_id"],
                    "amount_paise": refund_paise,
                    "idempotency_key": idempotency_key,
                },
            )
            msg = (
                f"Refund {refund_id} succeeded for {order_id}: {format_inr(refund_paise)} settled via "
                f"{committed_txn['gateway_txn_id']} after {attempts_done} gateway attempt(s) "
                f"(idempotency key: {idempotency_key})."
            )
            return (
                ApprovalResponse(
                    proposal_id=proposal_id,
                    order_id=order_id,
                    status="SUCCEEDED",
                    execution_phase="FINISHED",
                    outcome_code="REFUND_COMPLETED",
                    message=msg,
                    shipment_status=ship_status,
                    refund_status="COMPLETED",
                    refund_id=refund_id,
                    gateway_txn_id=committed_txn["gateway_txn_id"],
                    refund_paise=refund_paise,
                    idempotency_key=idempotency_key,
                    escalation_id=None,
                    attempts=attempts_done,
                    chat_trace_id=prop["chat_trace_id"], approval_trace_id=trace_id,
                    replayed=False,
                    trace_id=trace_id,
                    state_version=state_version,
                ),
                200,
            )

        # All bounded retries exhausted -> Persist loud escalation, ZERO refund rows!
        outcome_code = (
            "CANCELLED_REFUND_ESCALATED" if shipment_cancelled else "GATEWAY_FAILURE_ESCALATED"
        )
        escalation_id = f"ESC-{secrets.token_hex(4).upper()}"
        err_detail = last_error.message if last_error else "Gateway failure"
        if shipment_cancelled:
            summary = (
                f"PARTIAL FAILURE ESCALATED ({escalation_id}): Shipment for {order_id} was CANCELLED, "
                f"but the payment refund of {format_inr(refund_paise)} timed out after {attempts_done} attempts "
                f"({err_detail}). Zero local refunds recorded; escalated to Payments Ops with idempotency key "
                f"{idempotency_key} for manual reconciliation [POL-10 §2.1]."
            )
            conn.execute(
                "UPDATE orders SET status = 'CANCELLED_REFUND_ESCALATED', version = version + 1 WHERE order_id = ?",
                (order_id,),
            )
        else:
            summary = (
                f"REFUND ESCALATED ({escalation_id}): Payment gateway failed for {order_id} after {attempts_done} "
                f"attempts ({err_detail}). Zero local refunds recorded; escalated with idempotency key "
                f"{idempotency_key} [POL-10 §2.1]."
            )

        snapshot = {
            "order_id": order_id,
            "proposal_id": proposal_id,
            "shipment_status": ship_status,
            "refund_status": "UNCONFIRMED",
            "refund_paise": refund_paise,
            "idempotency_key": idempotency_key,
            "attempts": attempts_done,
            "last_error": err_detail,
        }
        conn.execute(
            """
            INSERT INTO escalations (
                escalation_id, operation_key, proposal_id, order_id, reason_code,
                summary, state_snapshot_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (escalation_id, f"refund:{proposal_id}", proposal_id, order_id, outcome_code, summary, json.dumps(snapshot), now_iso),
        )
        conn.execute(
            """
            UPDATE proposals
            SET status = 'ESCALATED',
                execution_phase = 'FINISHED',
                outcome_code = ?,
                attempts = ?,
                updated_at = ?
            WHERE proposal_id = ? AND execution_token = ?
            """,
            (outcome_code, attempts_done, now_iso, proposal_id, execution_token),
        )
        conn.execute(
            "UPDATE conversation_state SET pending_proposal_id = NULL, updated_at = ? "
            "WHERE id = 1 AND pending_proposal_id = ?",
            (now_iso, proposal_id),
        )
        state_version = bump_state_version(conn)
        append_event(
            conn,
            trace_id=trace_id,
            sequence=next_seq(),
            event_type="EXECUTION_ESCALATED",
            component="execution",
            status="ESCALATED",
            attempt=attempts_done,
            elapsed_ms=elapsed_ms(),
            details=snapshot,
        )
        return (
            ApprovalResponse(
                proposal_id=proposal_id,
                order_id=order_id,
                status="ESCALATED",
                execution_phase="FINISHED",
                outcome_code=outcome_code,
                message=summary,
                shipment_status=ship_status,
                refund_status="UNCONFIRMED",
                refund_id=None,
                gateway_txn_id=None,
                refund_paise=0,
                idempotency_key=idempotency_key,
                escalation_id=escalation_id,
                attempts=attempts_done,
                chat_trace_id=prop["chat_trace_id"], approval_trace_id=trace_id,
                replayed=False,
                trace_id=trace_id,
                state_version=state_version,
            ),
            200,
        )
