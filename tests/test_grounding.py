"""Tests for deterministic grounding verifier: citations, numbers, and execution claims."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.db import open_connection
from app.grounding import verify_and_ground
from app.policy import evaluate_order


def test_blocks_unretrieved_citation_and_unsupported_currency():
    res = verify_and_ground(
        "You get a ₹50,000 bonus refund under [POL-99 §9.9].",
        retrieved_section_ids={"POL-01 §2.1"},
        evidence_texts=["Standard window is 30 days. Shipping ₹200.00 is non-refundable."],
        user_message="What is the return policy?",
    )
    assert res.passed is False
    assert "UNRETRIEVED_CITATION:POL-99 §9.9" in res.violations
    assert "UNSUPPORTED_CURRENCY:₹50000.00" in res.violations
    assert "₹50,000" not in res.final_message


def test_blocks_premature_refund_completed_claim(seeded_db: Path):
    conn = open_connection(seeded_db)
    try:
        dec = evaluate_order(conn, "ORD-1003", "CHANGE_OF_MIND", as_of=date(2026, 12, 31))
    finally:
        conn.close()
    assert dec is not None
    res = verify_and_ground(
        "Your refund has been processed for ₹9,000.00 [ADD-2026-12 §1.1].",
        retrieved_section_ids={"ADD-2026-12 §1.1"},
        evidence_texts=[dec.summary],
        user_message="Refund ORD-1003",
        decision=dec,
    )
    assert res.passed is False
    assert "PREMATURE_EXECUTION_CLAIM" in res.violations
    assert "₹9,000.00" in res.final_message
    assert "No money has been moved yet" in res.final_message


def test_no_false_negatives_on_order_ids_dates_sections_or_indian_formatting(seeded_db: Path):
    conn = open_connection(seeded_db)
    try:
        dec = evaluate_order(conn, "ORD-1003", "CHANGE_OF_MIND", as_of=date(2026, 12, 31))
    finally:
        conn.close()
    assert dec is not None
    draft = (
        "For order ORD-1003 (placed 2026-12-05), a 10% restocking fee applies [ADD-2026-12 §1.1] [POL-02 §1.2]. "
        "Net refundable is ₹9,000 (₹10,000 − ₹1,000 fee). Confirmation click is required."
    )
    res = verify_and_ground(
        draft,
        retrieved_section_ids={"ADD-2026-12 §1.1", "POL-02 §1.2"},
        evidence_texts=[dec.summary],
        user_message="Check ORD-1003",
        decision=dec,
    )
    assert res.passed is True
    assert res.violations == []
