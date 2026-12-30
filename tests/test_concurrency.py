"""High-contention concurrency tests: 20 parallel approval clicks must yield strictly 1 payment."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.config import Settings
from app.db import open_connection
from app.execution import ProposalConflictError, approve_proposal, create_proposal, reject_proposal
from app.tools import sync_conversation_intent
from app.policy import evaluate_order


def test_20_concurrent_approvals_produce_exactly_one_refund(seeded_db: Path, settings: Settings):
    conn = open_connection(seeded_db)
    try:
        dec = evaluate_order(conn, "ORD-1001", "CHANGE_OF_MIND", as_of=settings.app_today)
    finally:
        conn.close()
    assert dec is not None
    intent = sync_conversation_intent(seeded_db, f"Refund {dec.order_id}", trace_id="tr_setup")
    prop = create_proposal(
        seeded_db, dec, chaos_mode=False, intent_version=intent["intent_version"], settings=settings, trace_id="tr_conc_stage"
    )

    def _worker(i: int):
        resp, code = approve_proposal(
            seeded_db,
            prop.id,
            settings=settings,
            trace_id=f"tr_conc_{i}",
            sleep_fn=lambda _: None,
        )
        return code, resp.status, resp.refund_id, resp.replayed

    with ThreadPoolExecutor(max_workers=20) as pool:
        results = list(pool.map(_worker, range(20)))

    assert all(code in (200, 202) for code, _, _, _ in results)
    non_replayed_success = [r for r in results if r[1] == "SUCCEEDED" and r[3] is False]
    assert len(non_replayed_success) == 1

    conn = open_connection(seeded_db)
    try:
        assert conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-1001'").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM gateway_txns WHERE order_id='ORD-1001'").fetchone()[0] == 1
    finally:
        conn.close()


def test_approve_vs_reject_race_is_mutually_exclusive(seeded_db: Path, settings: Settings):
    conn = open_connection(seeded_db)
    try:
        dec = evaluate_order(conn, "ORD-1002", "CHANGE_OF_MIND", as_of=settings.app_today)
    finally:
        conn.close()
    intent = sync_conversation_intent(seeded_db, f"Refund {dec.order_id}", trace_id="tr_setup")
    prop = create_proposal(
        seeded_db, dec, chaos_mode=False, intent_version=intent["intent_version"], settings=settings, trace_id="tr_race_stage"
    )

    def _do_approve():
        try:
            resp, _ = approve_proposal(
                seeded_db, prop.id, settings=settings, trace_id="tr_race_a", sleep_fn=lambda _: None
            )
            return ("APPROVED", resp.status)
        except ProposalConflictError as e:
            return ("APPROVE_CONFLICT", e.code)

    def _do_reject():
        try:
            rej = reject_proposal(seeded_db, prop.id, trace_id="tr_race_r")
            return ("REJECTED", rej.status)
        except ProposalConflictError as e:
            return ("REJECT_CONFLICT", e.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        fa = pool.submit(_do_approve)
        fr = pool.submit(_do_reject)
        ra, rr = fa.result(), fr.result()

    # Exactly one winner: either approved (and reject conflicted) OR rejected (and approve conflicted)
    conn = open_connection(seeded_db)
    try:
        ref_count = conn.execute("SELECT COUNT(*) FROM refunds WHERE order_id='ORD-1002'").fetchone()[0]
        final_status = conn.execute("SELECT status FROM proposals WHERE proposal_id=?", (prop.id,)).fetchone()[0]
    finally:
        conn.close()

    if final_status == "SUCCEEDED":
        assert ref_count == 1
        assert rr[0] == "REJECT_CONFLICT"
    else:
        assert final_status == "REJECTED"
        assert ref_count == 0
        assert ra[0] == "APPROVE_CONFLICT"
