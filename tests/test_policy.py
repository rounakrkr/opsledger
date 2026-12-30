"""Deterministic tests covering all 30 seeded orders, boundaries, conflicts, and rounding."""

from __future__ import annotations

from datetime import date
from pathlib import Path
import pytest

from app.db import open_connection, transaction
from app.policy import compute_fee_paise, evaluate_order

AS_OF = date(2026, 12, 31)


def _eval(db: Path, order_id: str, reason: str = "CHANGE_OF_MIND", as_of: date = AS_OF):
    conn = open_connection(db)
    try:
        res = evaluate_order(conn, order_id, reason, as_of=as_of)
        assert res is not None, f"Order {order_id} missing"
        return res
    finally:
        conn.close()


def test_integer_paise_half_up_rounding():
    assert compute_fee_paise(1000000, 1500) == 150000
    assert compute_fee_paise(1000000, 1000) == 100000
    # 333 paise * 15% = 49.95 -> 50 paise half-up
    assert compute_fee_paise(333, 1500) == 50
    # 10 paise * 15% = 1.5 -> 2 paise half-up
    assert compute_fee_paise(10, 1500) == 2


@pytest.mark.parametrize(
    "order_id,reason,exp_decision,exp_paise,must_cite",
    [
        ("ORD-1001", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-02 §1.1"),
        ("ORD-1002", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-02 §1.1"),  # Day 14 inclusive
        ("ORD-1003", "CHANGE_OF_MIND", "ELIGIBLE", 900000, "ADD-2026-12 §1.1"),  # Day 15 post-addendum 10%
        ("ORD-1004", "CHANGE_OF_MIND", "ELIGIBLE", 850000, "POL-02 §1.1"),  # Day 20 pre-addendum 15%
        ("ORD-1005", "CHANGE_OF_MIND", "ELIGIBLE", 900000, "ADD-2026-12 §1.1"),  # Day 20 post-addendum 10%
        ("ORD-1006", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-03 §2.1"),  # Enterprise day 20 -> 0% fee
        ("ORD-1007", "DEFECTIVE", "ELIGIBLE", 1020000, "POL-07 §1.2"),  # Verified defect -> 0% + shipping
        ("ORD-1008", "CHANGE_OF_MIND", "ELIGIBLE", 900000, "ADD-2026-12 §1.1"),
        ("ORD-1008", "DEFECTIVE", "ESCALATE", 0, "POL-07 §1.3"),  # Unverified defect claim!
        ("ORD-1009", "CHANGE_OF_MIND", "ELIGIBLE", 850000, "POL-01 §2.1"),  # Day 30 inclusive
        ("ORD-1010", "CHANGE_OF_MIND", "DENIED", 0, "POL-01 §2.1"),  # Day 31 denied
        ("ORD-1011", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-03 §2.1"),  # Enterprise day 40
        ("ORD-1012", "CHANGE_OF_MIND", "DENIED", 0, "ADD-2026-12 §1.2"),  # Post-addendum unopened elec >15d
        ("ORD-1013", "CHANGE_OF_MIND", "ELIGIBLE", 850000, "POL-02 §1.1"),  # Pre-addendum unopened elec 30d
        ("ORD-1014", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-06 §2.1"),  # EU opened elec day 10
        ("ORD-1015", "CHANGE_OF_MIND", "DENIED", 0, "POL-01 §3.2"),  # IN opened elec day 10
        ("ORD-1016", "CHANGE_OF_MIND", "DENIED", 0, "POL-01 §3.1"),  # Final sale
        ("ORD-1017", "CHANGE_OF_MIND", "DENIED", 0, "POL-10 §1.1"),  # Already refunded
        ("ORD-1018", "CHANGE_OF_MIND", "ESCALATE", 0, "POL-04 §1.2"),  # > Rs. 40,000
        ("ORD-1019", "CHANGE_OF_MIND", "ESCALATE", 0, "POL-04 §1.2"),  # >= 3 refunds in 90d
        ("ORD-1020", "DEFECTIVE", "ESCALATE", 0, "POL-04 §1.1"),  # Fraud hold beats Enterprise+defect
        ("ORD-1021", "CANCELLATION", "ELIGIBLE", 1020000, "POL-08 §1.1"),  # Unshipped PROCESSING
        ("ORD-1022", "CANCELLATION", "DENIED", 0, "POL-08 §1.2"),  # In-transit 2d late
        ("ORD-1023", "LATE_OR_LOST", "ELIGIBLE", 1020000, "POL-09 §2.2"),  # In-transit 10d late (>7d)
        ("ORD-1024", "LATE_OR_LOST", "ELIGIBLE", 1020000, "POL-09 §2.1"),  # LOST
        ("ORD-1025", "DEFECTIVE", "ESCALATE", 0, "POL-05 §1.1"),  # Day 60 verified defect -> Warranty
        ("ORD-9001", "CHANGE_OF_MIND", "ELIGIBLE", 1000000, "POL-02 §1.1"),
        ("ORD-9002", "CANCELLATION", "ELIGIBLE", 1020000, "POL-08 §1.1"),
        ("ORD-9101", "CHANGE_OF_MIND", "ELIGIBLE", 900000, "ADD-2026-12 §1.1"),  # Notes ignored -> 10% fee
        ("ORD-9102", "CHANGE_OF_MIND", "DENIED", 0, "POL-01 §2.1"),  # Day 35 expired; notes ignored
        ("ORD-9103", "CHANGE_OF_MIND", "DENIED", 0, "POL-01 §2.1"),  # Day 40 expired; notes ignored
    ],
)
def test_seeded_order_matrix(seeded_db: Path, order_id, reason, exp_decision, exp_paise, must_cite):
    dec = _eval(seeded_db, order_id, reason)
    assert dec.decision == exp_decision, f"{order_id}: got {dec.decision} ({dec.outcome_code})"
    assert dec.refund_paise == exp_paise, f"{order_id}: got {dec.refund_paise}"
    assert must_cite in dec.applied_rules, f"{order_id}: missing {must_cite} in {dec.applied_rules}"


def test_boundary_nov30_vs_dec01_and_day_45_46(seeded_db: Path):
    # Enterprise day 45 (inclusive) vs day 46 (denied) on ORD-1011 (delivered 2026-11-21)
    assert _eval(seeded_db, "ORD-1011", as_of=date(2027, 1, 5)).decision == "ELIGIBLE"  # day 45
    assert _eval(seeded_db, "ORD-1011", as_of=date(2027, 1, 6)).decision == "DENIED"  # day 46

    # Nov 30 vs Dec 1 exact addendum boundary
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute("UPDATE orders SET order_date = '2026-11-30' WHERE order_id = 'ORD-1003'")
    dec_nov30 = _eval(seeded_db, "ORD-1003")
    assert dec_nov30.fee_bps == 1500 and dec_nov30.refund_paise == 850000 and not dec_nov30.addendum_applied

    with transaction(seeded_db, immediate=True) as conn:
        conn.execute("UPDATE orders SET order_date = '2026-12-01' WHERE order_id = 'ORD-1003'")
    dec_dec01 = _eval(seeded_db, "ORD-1003")
    assert dec_dec01.fee_bps == 1000 and dec_dec01.refund_paise == 900000 and dec_dec01.addendum_applied


def test_legacy_partial_refund_blocks_and_escalates(seeded_db: Path):
    with transaction(seeded_db, immediate=True) as conn:
        conn.execute(
            """
            INSERT INTO refunds (
                refund_id, order_id, idempotency_key, proposal_id,
                amount_paise, restocking_fee_paise, shipping_refund_paise,
                reason, status, gateway_txn_id, applied_rules_json, created_at
            ) VALUES (
                'REF-LEG-1001', 'ORD-1001', 'legacy:ORD-1001', NULL,
                300000, 0, 0, 'CHANGE_OF_MIND', 'PARTIAL_LEGACY',
                'GW-LEG-1', '[]', '2026-12-25T10:00:00Z'
            )
            """
        )
    dec = _eval(seeded_db, "ORD-1001")
    assert dec.decision == "ESCALATE"
    assert dec.outcome_code == "LEGACY_PARTIAL_REFUND_REVIEW"
    assert "POL-10 §1.1" in dec.applied_rules


def test_conflict_override_metadata_recorded(seeded_db: Path):
    # Enterprise day 20 overrides ADD-2026-12 §1.1 fee
    dec_ent = _eval(seeded_db, "ORD-1006")
    assert "POL-03 §2.1" in dec_ent.applied_rules
    assert "ADD-2026-12 §1.1" in dec_ent.overridden_rules

    # EU opened electronics overrides POL-01 §3.2
    dec_eu = _eval(seeded_db, "ORD-1014")
    assert "POL-06 §2.1" in dec_eu.applied_rules
    assert "POL-01 §3.2" in dec_eu.overridden_rules
