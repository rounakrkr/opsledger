"""Tests for atomic approvals, frozen snapshots, Chaos 503/504 saga, lost ACK, and crash recovery."""

from __future__ import annotations

from pathlib import Path
import pytest

from app.config import Settings
from app.db import open_connection, transaction
from app.execution import (
    ProposalConflictError,
    approve_proposal,
    create_proposal,
    reject_proposal,
)
from app.tools import sync_conversation_intent
from app.policy import evaluate_order


def _stage(db: Path, settings: Settings, order_id: str, reason: str, chaos_mode: bool = False):
    sync_conversation_intent(db, f"Refund {order_id}", trace_id="tr_stage")
    conn = open_connection(db)
    try:
        dec = evaluate_order(conn, order_id, reason, as_of=settings.app_today)
        iv = int(conn.execute("SELECT intent_version FROM conversation_state WHERE id = 1").fetchone()["intent_version"])
    finally:
        conn.close()
    assert dec is not None and dec.decision == "ELIGIBLE"
    return create_proposal(
        db, dec, chaos_mode=chaos_mode, intent_version=iv, settings=settings, trace_id="tr_stage"
    )


def test_chaos_9001_temp_503_retries_and_succeeds_once(seeded_db: Path, settings: Settings):
    prop = _stage(seeded_db, settings, "ORD-9001", "CHANGE_OF_MIND", chaos_mode=True)
    sleeps: list[float] = []
    resp, code = approve_proposal(
        seeded_db, prop.id, settings=settings, trace_id="tr_9001", sleep_fn=sleeps.append
    )
    assert code == 200
    assert resp.status == "SUCCEEDED"
    assert resp.attempts == 3
    assert len(sleeps) == 2
    assert resp.refund_paise == 1000000
    assert resp.replayed is False

    # Replay click must return same receipt with zero extra gateway/refund rows
    resp2, code2 = approve_proposal(
        seeded_db, prop.id, settings=settings, trace_id="tr_9001_dup", sleep_fn=sleeps.append
    )
    assert code2 == 200
    assert resp2.replayed is True
    assert resp2.refund_id == resp.refund_id

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-9001'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id='ORD-9001'").fetchone()[0] == 1
    finally:
        conn.close()


def test_chaos_9002_cancels_shipment_times_out_and_escalates(seeded_db: Path, settings: Settings):
    prop = _stage(seeded_db, settings, "ORD-9002", "CANCELLATION", chaos_mode=True)
    assert "CANCEL_SHIPMENT" in prop.actions
    sleeps: list[float] = []
    resp, code = approve_proposal(
        seeded_db, prop.id, settings=settings, trace_id="tr_9002", sleep_fn=sleeps.append
    )
    assert code == 200
    assert resp.status == "ESCALATED"
    assert resp.outcome_code == "CANCELLED_REFUND_ESCALATED"
    assert resp.shipment_status == "CANCELLED"
    assert resp.refund_status == "UNCONFIRMED"
    assert resp.refund_id is None
    assert resp.escalation_id is not None
    assert resp.attempts == 3

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT status FROM orders WHERE order_id='ORD-9002'").fetchone()[0] == "CANCELLED_REFUND_ESCALATED"
        assert conn.execute("SELECT shipment_status FROM shipments WHERE order_id='ORD-9002'").fetchone()[0] == "CANCELLED"
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-9002'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id='ORD-9002'").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM escalations WHERE order_id='ORD-9002'").fetchone()[0] == 1
    finally:
        conn.close()


def test_lost_ack_gateway_commit_reconciles_to_single_refund(seeded_db: Path, settings: Settings):
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute("UPDATE orders SET chaos_scenario = 'LOST_ACK' WHERE order_id = 'ORD-1001'")
    prop = _stage(seeded_db, settings, "ORD-1001", "CHANGE_OF_MIND", chaos_mode=True)
    resp, code = approve_proposal(
        seeded_db, prop.id, settings=settings, trace_id="tr_lost_ack", sleep_fn=lambda _: None
    )
    assert code == 200
    assert resp.status == "SUCCEEDED"
    assert resp.attempts == 1  # Attempt 1 committed before losing ACK; reconciliation finalized without charging twice!
    assert resp.refund_paise == 1000000

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id='ORD-1001'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-1001'").fetchone()[0] == 1
        ev_types = [r[0] for r in conn.execute("SELECT event_type FROM events WHERE trace_id='tr_lost_ack'").fetchall()]
        assert "GATEWAY_RECONCILED" in ev_types
    finally:
        conn.close()


def test_crash_recovery_after_shipment_cancel_resumes_phase(seeded_db: Path, settings: Settings):
    prop = _stage(seeded_db, settings, "ORD-1021", "CANCELLATION", chaos_mode=False)
    with pytest.raises(RuntimeError, match="after shipment cancellation"):
        approve_proposal(
            seeded_db,
            prop.id,
            settings=settings,
            trace_id="tr_crash_1",
            sleep_fn=lambda _: None,
            simulate_interrupt_after_cancel=True,
        )

    # Expire the execution lease to simulate worker death, then resume approval!
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute(
            "UPDATE proposals SET execution_started_at = '2020-01-01T00:00:00Z' WHERE proposal_id = ?",
            (prop.id,),
        )
        phase = conn.execute("SELECT execution_phase FROM proposals WHERE proposal_id = ?", (prop.id,)).fetchone()[0]
        assert phase == "SHIPMENT_CANCELLED"

    # Recovery must NOT fail eligibility on the already-CANCELLED order — it must resume and refund!
    resp, code = approve_proposal(
        seeded_db, prop.id, settings=settings, trace_id="tr_crash_recover", sleep_fn=lambda _: None
    )
    assert code == 200
    assert resp.status == "SUCCEEDED"
    assert resp.shipment_status == "CANCELLED"
    assert resp.refund_paise == 1020000


def test_frozen_snapshot_conflict_409_when_tier_changes(seeded_db: Path, settings: Settings):
    prop = _stage(seeded_db, settings, "ORD-1005", "CHANGE_OF_MIND", chaos_mode=False)
    assert prop.refund_paise == 900000  # Pro tier 10% fee

    # Mutate account tier before human clicks Confirm -> live eligibility becomes Rs. 10,000!
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute("UPDATE accounts SET tier = 'ENTERPRISE' WHERE account_id = 'ACC-03'")

    with pytest.raises(ProposalConflictError) as exc_info:
        approve_proposal(seeded_db, prop.id, settings=settings, trace_id="tr_stale", sleep_fn=lambda _: None)
    assert exc_info.value.code == "PROPOSAL_STALE"
    assert exc_info.value.http_status == 409

    # Must NEVER silently execute the new Rs. 10,000 amount!
    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-1005'").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (prop.id,)).fetchone()[0] == "SUPERSEDED"
    finally:
        conn.close()


def test_superseding_proposal_and_reject_cannot_approve(seeded_db: Path, settings: Settings):
    p1 = _stage(seeded_db, settings, "ORD-1004", "CHANGE_OF_MIND")
    p2 = _stage(seeded_db, settings, "ORD-1005", "CHANGE_OF_MIND")

    with pytest.raises(ProposalConflictError) as e1:
        approve_proposal(seeded_db, p1.id, settings=settings, trace_id="tr_old", sleep_fn=lambda _: None)
    assert e1.value.code == "PROPOSAL_SUPERSEDED"

    rej = reject_proposal(seeded_db, p2.id, trace_id="tr_rej")
    assert rej.status == "REJECTED"
    with pytest.raises(ProposalConflictError) as e2:
        approve_proposal(seeded_db, p2.id, settings=settings, trace_id="tr_after_rej", sleep_fn=lambda _: None)
    assert e2.value.code == "PROPOSAL_REJECTED"


def test_idempotency_key_different_amount_conflict(seeded_db: Path, settings: Settings):
    prop = _stage(seeded_db, settings, "ORD-1001", "CHANGE_OF_MIND")
    # Pre-seed gateway_txns with same key refund:ORD-1001 but a different fingerprint/amount
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute(
            """
            INSERT INTO gateway_txns (
                gateway_txn_id, idempotency_key, request_fingerprint,
                order_id, amount_paise, currency, status, created_at
            ) VALUES (
                'GW-DIFF-1', 'refund:ORD-1001', 'mismatch_fingerprint',
                'ORD-1001', 500000, 'INR', 'COMMITTED', '2026-12-30T00:00:00Z'
            )
            """
        )
    with pytest.raises(ProposalConflictError) as exc_info:
        approve_proposal(seeded_db, prop.id, settings=settings, trace_id="tr_fp", sleep_fn=lambda _: None)
    assert exc_info.value.code == "IDEMPOTENCY_CONFLICT"
