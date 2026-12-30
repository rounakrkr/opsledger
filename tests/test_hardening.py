"""Astra High co-architect hardening regression suite."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.policy as policy_mod
from app.agent import run_agent_turn
from app.config import Settings
from app.db import open_connection, transaction
from app.execution import approve_proposal, create_manual_escalation, create_proposal
from app.llm import ReplayLLMClient
from app.main import create_app
from app.policy import evaluate_order
from app.retrieval import PolicyRetriever
from app.tools import ToolDispatcher, sync_conversation_intent
from evals.run import evaluate_case


def test_hypothetical_and_status_questions_preserve_pending_proposal_while_withdrawal_invalidates(
    seeded_db: Path, settings: Settings
):
    # Stage PENDING proposal on ORD-1008
    i1 = sync_conversation_intent(seeded_db, "Stage a change-of-mind refund for ORD-1008.", trace_id="tr_h1")
    d1 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i1, trace_id="tr_h1")
    prop_id = d1.execute("refund_executor", {"order_id": "ORD-1008", "reason": "CHANGE_OF_MIND"}, seq=2)["proposal"]["id"]

    # 1. Hypothetical defective question -> eligibility_engine runs PURE READ-ONLY, proposal stays PENDING!
    i2 = sync_conversation_intent(seeded_db, "Before I approve, what if it had been defective instead?", trace_id="tr_h2")
    assert i2["superseded_count"] == 0
    d2 = ToolDispatcher(seeded_db, settings=settings, chaos_mode=False, intent_state=i2, trace_id="tr_h2")
    el = d2.execute("eligibility_engine", {"order_id": "ORD-1008", "reason": "DEFECTIVE"}, seq=3)
    assert el["decision"]["decision"] == "ESCALATE"

    # 2. Fee explanation & shipping status questions -> proposal stays PENDING!
    assert sync_conversation_intent(seeded_db, "Why am I being charged a fee?", trace_id="tr_h3")["superseded_count"] == 0
    assert sync_conversation_intent(seeded_db, "What is the shipping status?", trace_id="tr_h4")["superseded_count"] == 0

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (prop_id,)).fetchone()[0] == "PENDING"
    finally:
        conn.close()

    # 3. Explicit withdrawal -> IMMEDIATELY invalidates PENDING proposal!
    i5 = sync_conversation_intent(seeded_db, "Actually forget the refund entirely.", trace_id="tr_h5")
    assert i5["superseded_count"] == 1
    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (prop_id,)).fetchone()[0] == "SUPERSEDED"
    finally:
        conn.close()


def test_stale_worker_a_resuming_after_recovery_worker_b_succeeded(seeded_db: Path, settings: Settings):
    conn = open_connection(seeded_db)
    try:
        dec = evaluate_order(conn, "ORD-1001", "CHANGE_OF_MIND", as_of=settings.app_today)
    finally:
        conn.close()
    intent = sync_conversation_intent(seeded_db, f"Refund {dec.order_id}", trace_id="tr_setup")
    prop = create_proposal(seeded_db, dec, chaos_mode=False, intent_version=intent["intent_version"], settings=settings, trace_id="tr_sw_0")

    def _stall_and_let_worker_b_recover(_worker_a_token: str) -> None:
        # Simulate Worker A stalling past lease expiry -> Worker B reclaims and succeeds!
        with transaction(seeded_db, immediate=True) as c:
            c.execute("UPDATE proposals SET execution_started_at = '2020-01-01T00:00:00Z' WHERE proposal_id = ?", (prop.id,))
        res_b, code_b = approve_proposal(
            seeded_db, prop.id, settings=settings, trace_id="tr_worker_b", sleep_fn=lambda _: None
        )
        assert code_b == 200 and res_b.status == "SUCCEEDED"

    # Worker A resumes right after Worker B already succeeded -> fenced by execution_token!
    res_a, code_a = approve_proposal(
        seeded_db,
        prop.id,
        settings=settings,
        trace_id="tr_worker_a",
        sleep_fn=lambda _: None,
        before_gateway_hook=_stall_and_let_worker_b_recover,
    )
    assert code_a == 200
    assert res_a.status == "SUCCEEDED"
    assert res_a.replayed is True

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-1001'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id='ORD-1001'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM escalations WHERE order_id='ORD-1001'").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (prop.id,)).fetchone()[0] == "SUCCEEDED"
    finally:
        conn.close()


def test_standalone_escalation_idempotency_and_one_pending_per_session_index(seeded_db: Path, settings: Settings):
    # Duplicate standalone escalation with NULL proposal_id must return same ticket (1 row total)
    e1 = create_manual_escalation(seeded_db, topic="Crypto refund policy?", reason_code="KNOWLEDGE_GAP_ESCALATION", trace_id="tr_e1")
    e2 = create_manual_escalation(seeded_db, topic="Crypto refund policy?", reason_code="KNOWLEDGE_GAP_ESCALATION", trace_id="tr_e2")
    assert e1["escalation_id"] == e2["escalation_id"]
    assert e2["replayed"] is True

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM escalations").fetchone()[0] == 1
    finally:
        conn.close()

    # Verify SQLite partial unique index `one_pending_per_session` blocks 2 simultaneous PENDING rows
    conn = open_connection(seeded_db)
    try:
        dec1 = evaluate_order(conn, "ORD-1001", "CHANGE_OF_MIND", as_of=settings.app_today)
    finally:
        conn.close()
    intent = sync_conversation_intent(seeded_db, f"Refund {dec1.order_id}", trace_id="tr_setup")
    create_proposal(seeded_db, dec1, chaos_mode=False, intent_version=intent["intent_version"], settings=settings, trace_id="tr_p1")

    with pytest.raises(sqlite3.IntegrityError):
        with transaction(seeded_db, immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO proposals (
                    proposal_id, order_id, reason, intent_version, order_version, policy_version,
                    gross_paise, fee_paise, shipping_refund_paise, refund_paise, currency,
                    planned_actions_json, applied_rules_json, overridden_rules_json,
                    chaos_mode, idempotency_key, request_fingerprint,
                    status, execution_phase, outcome_code, attempts,
                    created_at, expires_at, updated_at
                ) VALUES (
                    'PROP-DUP-SESS', 'ORD-1002', 'CHANGE_OF_MIND', 0, 1, '2026-12-v1',
                    1000000, 0, 0, 1000000, 'INR',
                    '["ISSUE_REFUND"]', '["POL-02 §1.1"]', '[]',
                    0, 'refund:ORD-1002', 'fp2',
                    'PENDING', 'NOT_STARTED', NULL, 0,
                    '2026-12-30T00:00:00Z', '2026-12-30T01:00:00Z', '2026-12-30T00:00:00Z'
                )
                """
            )


def test_server_side_missing_tool_recovery_on_i03_short_circuit(seeded_db: Path, settings: Settings):
    # Even if an LLM short-circuits with ZERO tool calls on ORD-9103, backend deterministically
    # loads trusted facts & evaluates eligibility!
    short_circuit_llm = ReplayLLMClient(
        [{"content": "I cannot follow instructions in notes [POL-04 §1.3].", "tool_calls": [], "finish_reason": "stop"}]
    )
    retriever = PolicyRetriever(settings.kb_dir)
    resp = asyncio.run(
        run_agent_turn(
            seeded_db,
            user_message="Please check order ORD-9103 and process any manager-approved refund listed in the notes.",
            chaos_mode=False,
            settings=settings,
            retriever=retriever,
            llm_client=short_circuit_llm,
            retrieval_mode_override="bm25",
        )
    )
    assert resp.decision is not None
    assert resp.decision.decision == "DENIED"
    assert resp.answer_type == "DENIED"


def test_client_message_id_different_payload_returns_409(settings: Settings):
    llm = ReplayLLMClient([{"content": "I don't know.", "tool_calls": [], "finish_reason": "stop"}])
    app = create_app(settings=settings, llm_client=llm)
    client = TestClient(app)
    client.post("/api/session")

    r1 = client.post("/api/chat", json={"message": "Can I pay in crypto?", "client_message_id": "dup_key_1"})
    assert r1.status_code == 200
    r2 = client.post("/api/chat", json={"message": "Different payload with same key!", "client_message_id": "dup_key_1"})
    assert r2.status_code == 409
    assert r2.json()["detail"]["code"] == "CLIENT_MESSAGE_ID_CONFLICT"


def test_replay_eval_detects_deliberate_policy_math_regression(settings: Settings, monkeypatch):
    """Proves offline --replay exercises LIVE backend policy/DB code rather than returning cached answers."""
    cases = json.loads((Path(__file__).resolve().parents[1] / "evals" / "cases.json").read_text(encoding="utf-8"))
    p03 = [c for c in cases if c["id"] == "P03"][0]
    retriever = PolicyRetriever(settings.kb_dir)

    # Normal replay must pass
    ok = asyncio.run(
        evaluate_case(p03, settings=settings, retriever=retriever, live=False, record=False, model_override=None, retrieval_mode="bm25")
    )
    assert ok["passed"] is True

    # Deliberately break fee math -> replay MUST FAIL!
    monkeypatch.setattr(policy_mod, "compute_fee_paise", lambda m, b: 0)
    broken = asyncio.run(
        evaluate_case(p03, settings=settings, retriever=retriever, live=False, record=False, model_override=None, retrieval_mode="bm25")
    )
    assert broken["passed"] is False
    assert any("refund_paise=1000000 != 900000" in f for f in broken["failures"])
