"""Pure deterministic policy engine resolved by independent dimensions.

Rules live strictly in Python code; the LLM never computes windows, tiers, fees, or refund math.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any, Optional

from app.config import format_inr
from app.schemas import PolicyDecision, ReasonCode

ADDENDUM_EFFECTIVE_DATE = date(2026, 12, 1)
HIGH_VALUE_LIMIT_PAISE = 4_000_000  # Rs. 40,000.00
VELOCITY_LIMIT_90D = 3
SLA_BREACH_DAYS = 7
WARRANTY_DAYS = 365
EU_COOLING_OFF_DAYS = 14


def compute_fee_paise(merchandise_paise: int, fee_bps: int) -> int:
    """Deterministic half-up integer rounding in paise (POL-02 §1.2)."""
    if merchandise_paise < 0 or fee_bps < 0:
        raise ValueError("Monetary values and basis points must be non-negative.")
    return (merchandise_paise * fee_bps + 5000) // 10000


def fetch_order_bundle(conn: sqlite3.Connection, order_id: str) -> Optional[dict[str, Any]]:
    """Fetch joined order + account + shipment + existing refund records."""
    row = conn.execute(
        """
        SELECT
            o.*,
            a.customer_name, a.email, a.tier, a.region, a.refund_count_90d, a.fraud_hold,
            s.shipment_id, s.carrier, s.tracking_code, s.shipment_status,
            s.promised_delivery_date, s.actual_delivery_date,
            s.damaged_in_transit_verified, s.carrier_notes, s.cancelled_at
        FROM orders o
        JOIN accounts a ON a.account_id = o.account_id
        LEFT JOIN shipments s ON s.order_id = o.order_id
        WHERE o.order_id = ?
        """,
        (order_id,),
    ).fetchone()
    if row is None:
        return None
    bundle = dict(row)
    # A claim reserves a velocity slot until it either settles or escalates.
    bundle["reserved_refunds"] = conn.execute(
        "SELECT COUNT(*) FROM proposals p JOIN orders o USING(order_id) "
        "WHERE o.account_id=? AND p.status='EXECUTING' AND p.order_id<>?",
        (bundle["account_id"], order_id),
    ).fetchone()[0]
    refund_row = conn.execute(
        "SELECT * FROM refunds WHERE order_id = ? LIMIT 1", (order_id,)
    ).fetchone()
    bundle["existing_refund"] = dict(refund_row) if refund_row else None
    esc_row = conn.execute(
        "SELECT * FROM escalations WHERE order_id = ? ORDER BY created_at DESC LIMIT 1",
        (order_id,),
    ).fetchone()
    bundle["latest_escalation"] = dict(esc_row) if esc_row else None
    return bundle


def evaluate_order_bundle(
    bundle: dict[str, Any],
    reason: ReasonCode,
    *,
    as_of: date,
    policy_version: str = "2026-12-v1",
) -> PolicyDecision:
    """Resolve eligibility and exact refund paise across independent policy dimensions."""
    order_id = bundle["order_id"]
    tier = bundle["tier"]
    region = bundle["region"]
    category = bundle["category"]
    merchandise_paise = int(bundle["item_price_paise"])
    shipping_paise = int(bundle["shipping_paise"])
    total_paid_paise = int(bundle["total_paid_paise"])
    order_date = date.fromisoformat(bundle["order_date"])
    addendum_active = order_date >= ADDENDUM_EFFECTIVE_DATE

    applied: list[str] = []
    overridden: list[str] = []

    def add_applied(*rules: str) -> None:
        for r in rules:
            if r not in applied:
                applied.append(r)

    def add_overridden(*rules: str) -> None:
        for r in rules:
            if r not in overridden:
                overridden.append(r)

    # ------------------------------------------------------------------
    # Dimension 1: Payment Permission Hard Stops (Highest Authority)
    # ------------------------------------------------------------------
    if bundle["payment_status"] != "PAID" or total_paid_paise <= 0:
        add_applied("POL-10 §1.2")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="UNPAID_ORDER",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            summary=f"Order {order_id} is unpaid and cannot be refunded [POL-10 §1.2].",
        )

    existing_refund = bundle.get("existing_refund")
    if existing_refund is not None:
        add_applied("POL-10 §1.1")
        if existing_refund["status"] == "PARTIAL_LEGACY":
            return PolicyDecision(
                order_id=order_id,
                reason_requested=reason,
                decision="ESCALATE",
                outcome_code="LEGACY_PARTIAL_REFUND_REVIEW",
                policy_version=policy_version,
                addendum_applied=addendum_active,
                merchandise_paise=merchandise_paise,
                shipping_paise=shipping_paise,
                applied_rules=applied,
                escalation_reason_code="LEGACY_PARTIAL_REFUND_REVIEW",
                summary=(
                    f"Order {order_id} already has a legacy partial refund ({existing_refund['refund_id']}). "
                    "Automated second refunds are blocked; human accounting review required [POL-10 §1.1]."
                ),
            )
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="ALREADY_REFUNDED",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            summary=(
                f"Order {order_id} was already refunded ({existing_refund['refund_id']} for "
                f"{format_inr(int(existing_refund['amount_paise']))}). OpsLedger allows at most one refund per order [POL-10 §1.1]."
            ),
        )

    if int(bundle["fraud_hold"]) == 1 or int(bundle["chargeback_active"]) == 1:
        add_applied("POL-04 §1.1")
        if tier == "ENTERPRISE":
            add_overridden("POL-03 §2.1")
        if int(bundle["defect_verified"]) == 1:
            add_overridden("POL-07 §1.2")
        flag = "fraud hold" if int(bundle["fraud_hold"]) == 1 else "active chargeback"
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="FRAUD_OR_CHARGEBACK_HOLD",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            overridden_rules=overridden,
            escalation_reason_code="FRAUD_OR_CHARGEBACK_HOLD",
            summary=(
                f"Automated refund for {order_id} is blocked due to an active {flag}. "
                "Human review required by Risk & Fraud Operations with ₹0.00 automated payout [POL-04 §1.1]."
            ),
        )

    if total_paid_paise > HIGH_VALUE_LIMIT_PAISE:
        add_applied("POL-04 §1.2")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="HIGH_VALUE_THRESHOLD",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="HIGH_VALUE_THRESHOLD",
            summary=(
                f"Order {order_id} paid total ({format_inr(total_paid_paise)}) exceeds the ₹40,000.00 "
                "automated limit and requires Senior Operations Manager review [POL-04 §1.2]."
            ),
        )

    reserved = int(bundle.get("reserved_refunds", 0))
    if int(bundle["refund_count_90d"]) + reserved >= VELOCITY_LIMIT_90D:
        add_applied("POL-04 §1.2")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="REFUND_VELOCITY_LIMIT",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="REFUND_VELOCITY_LIMIT",
            summary=(
                f"Account {bundle['account_id']} has {bundle['refund_count_90d']} refunds in the last 90 days "
                f"and {reserved} in progress (threshold: 3). Human review required [POL-04 §1.2]."
            ),
        )

    # ------------------------------------------------------------------
    # Dimension 2: Fulfilment Lifecycle (Cancelled / Pre-Dispatch / In-Transit)
    # ------------------------------------------------------------------
    order_status = bundle["status"]
    shipment_status = bundle.get("shipment_status")

    if order_status == "CANCELLED_REFUND_ESCALATED":
        add_applied("POL-10 §2.1")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="CANCELLED_REFUND_ESCALATED",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="CANCELLED_REFUND_ESCALATED",
            summary=(
                f"Order {order_id} shipment is already cancelled and awaiting manual payment reconciliation "
                "from a prior gateway timeout [POL-10 §2.1]."
            ),
        )

    if order_status == "CANCELLED":
        add_applied("POL-08 §1.1")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="ORDER_ALREADY_CANCELLED",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            summary=f"Order {order_id} is already cancelled [POL-08 §1.1].",
        )

    if order_status in ("PROCESSING", "PACKED"):
        if shipment_status not in ("PENDING", "PACKED"):
            return PolicyDecision(
                order_id=order_id, reason_requested=reason, decision="DENIED",
                outcome_code="SHIPMENT_NOT_CANCELLABLE", policy_version=policy_version,
                addendum_applied=addendum_active, applied_rules=["POL-08 §1.1"],
                summary="Shipment is not confirmed as pre-dispatch. Cancellation blocked [POL-08 §1.1].",
            )
        add_applied("POL-08 §1.1", "POL-02 §1.2")
        refund_paise = min(total_paid_paise, merchandise_paise + shipping_paise)
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ELIGIBLE",
            outcome_code="PRE_DISPATCH_CANCELLATION",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            fee_bps=0,
            fee_paise=0,
            shipping_refund_paise=shipping_paise,
            refund_paise=refund_paise,
            planned_actions=["CANCEL_SHIPMENT", "ISSUE_REFUND", "ESCALATE_IF_FAILED"],
            applied_rules=applied,
            requires_human_approval=True,
            summary=(
                f"Order {order_id} is {order_status} (pre-dispatch) and eligible for cancellation plus a full "
                f"refund of {format_inr(refund_paise)} ({format_inr(merchandise_paise)} merchandise + "
                f"{format_inr(shipping_paise)} shipping, 0% fee) [POL-08 §1.1] [POL-02 §1.2]."
            ),
        )

    if order_status == "IN_TRANSIT":
        if shipment_status == "LOST":
            add_applied("POL-09 §2.1", "POL-02 §1.2")
            refund_paise = min(total_paid_paise, merchandise_paise + shipping_paise)
            return PolicyDecision(
                order_id=order_id,
                reason_requested=reason,
                decision="ELIGIBLE",
                outcome_code="LOST_SHIPMENT_REFUND",
                policy_version=policy_version,
                addendum_applied=addendum_active,
                merchandise_paise=merchandise_paise,
                shipping_paise=shipping_paise,
                fee_bps=0,
                fee_paise=0,
                shipping_refund_paise=shipping_paise,
                refund_paise=refund_paise,
                planned_actions=["ISSUE_REFUND", "ESCALATE_IF_FAILED"],
                applied_rules=applied,
                requires_human_approval=True,
                summary=(
                    f"Order {order_id} shipment is confirmed LOST and eligible for a full refund of "
                    f"{format_inr(refund_paise)} (merchandise + shipping, 0% fee) [POL-09 §2.1] [POL-02 §1.2]."
                ),
            )
        promised = date.fromisoformat(bundle["promised_delivery_date"])
        delay_days = (as_of - promised).days
        if delay_days > SLA_BREACH_DAYS:
            add_applied("POL-09 §2.2", "POL-02 §1.2")
            refund_paise = min(total_paid_paise, merchandise_paise + shipping_paise)
            return PolicyDecision(
                order_id=order_id,
                reason_requested=reason,
                decision="ELIGIBLE",
                outcome_code="SLA_BREACH_REFUND",
                policy_version=policy_version,
                addendum_applied=addendum_active,
                merchandise_paise=merchandise_paise,
                shipping_paise=shipping_paise,
                fee_bps=0,
                fee_paise=0,
                shipping_refund_paise=shipping_paise,
                refund_paise=refund_paise,
                planned_actions=["ISSUE_REFUND", "ESCALATE_IF_FAILED"],
                applied_rules=applied,
                requires_human_approval=True,
                summary=(
                    f"Order {order_id} is {delay_days} days past its promised delivery date (> {SLA_BREACH_DAYS} days SLA breach) "
                    f"and eligible for a full refund of {format_inr(refund_paise)} [POL-09 §2.2] [POL-02 §1.2]."
                ),
            )
        add_applied("POL-08 §1.2", "POL-09 §2.2")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="IN_TRANSIT_NOT_ELIGIBLE",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            summary=(
                f"Order {order_id} is currently IN_TRANSIT (delay: {max(delay_days, 0)} days, within the 7-day SLA grace window). "
                "Self-service cancellation and SLA refund are not eligible [POL-08 §1.2] [POL-09 §2.2]."
            ),
        )

    # ------------------------------------------------------------------
    # Dimension 3: Post-Delivery Trusted Defect vs Unverified Claim
    # ------------------------------------------------------------------
    defect_verified = int(bundle["defect_verified"]) == 1
    transit_damaged_verified = int(bundle.get("damaged_in_transit_verified") or 0) == 1

    if reason == "DEFECTIVE" and not defect_verified:
        add_applied("POL-07 §1.1", "POL-07 §1.3")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="UNVERIFIED_DEFECT_REVIEW",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="UNVERIFIED_DEFECT_REVIEW",
            summary=(
                f"Order {order_id} does not have a verified defect flag in the database (defect_verified=false). "
                "Fee and shipping waivers cannot be granted automatically; human review required for QA inspection [POL-07 §1.1] [POL-07 §1.3]."
            ),
        )

    if reason == "LATE_OR_LOST" and order_status == "DELIVERED":
        add_applied("POL-09 §2.1")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="DELIVERY_DISPUTE_REVIEW",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="DELIVERY_DISPUTE_REVIEW",
            summary=(
                f"Order {order_id} is marked DELIVERED by the carrier, so a non-delivery ('never arrived') claim "
                "cannot be refunded automatically; human review required for proof-of-delivery investigation [POL-09 §2.1]."
            ),
        )

    if reason == "TRANSIT_DAMAGE" and not transit_damaged_verified:
        add_applied("POL-07 §1.1", "POL-07 §1.3")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="UNVERIFIED_TRANSIT_DAMAGE_REVIEW",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="UNVERIFIED_TRANSIT_DAMAGE_REVIEW",
            summary=(
                f"Order {order_id} has no verified transit damage record. "
                "Human review required for carrier damage verification [POL-07 §1.1] [POL-07 §1.3]."
            ),
        )

    is_verified_defect = (
        (reason == "DEFECTIVE" and defect_verified)
        or (reason == "TRANSIT_DAMAGE" and transit_damaged_verified)
    )

    if not bundle.get("delivered_date"):
        add_applied("POL-01 §2.1")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="ESCALATE",
            outcome_code="MISSING_DELIVERY_DATE",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            applied_rules=applied,
            escalation_reason_code="MISSING_DELIVERY_DATE",
            summary=f"Order {order_id} lacks a verified delivery date; human review required [POL-01 §2.1].",
        )

    delivered_date = date.fromisoformat(bundle["delivered_date"])
    days_since_delivery = (as_of - delivered_date).days
    opened = int(bundle["opened"]) == 1

    # ------------------------------------------------------------------
    # Dimension 4 & 5: Return Window Resolution (Tier / Defect / Addendum / Base)
    # ------------------------------------------------------------------
    if tier == "ENTERPRISE":
        window_days = 45
        add_applied("POL-03 §2.1")
        add_overridden("POL-01 §2.1")
        if category == "electronics" and addendum_active and not opened:
            add_overridden("ADD-2026-12 §1.2")
    elif is_verified_defect:
        window_days = 30
        add_applied("POL-07 §1.2", "POL-01 §2.1")
        if category == "electronics" and addendum_active:
            add_applied("ADD-2026-12 §1.3")
    elif category == "electronics" and not opened and addendum_active:
        window_days = 15
        add_applied("ADD-2026-12 §1.2")
        add_overridden("POL-01 §2.1")
    else:
        window_days = 30
        add_applied("POL-01 §2.1")

    if days_since_delivery > window_days:
        if is_verified_defect and days_since_delivery <= WARRANTY_DAYS:
            add_applied("POL-05 §1.1")
            return PolicyDecision(
                order_id=order_id,
                reason_requested=reason,
                decision="ESCALATE",
                outcome_code="WARRANTY_REPLACEMENT_REVIEW",
                policy_version=policy_version,
                addendum_applied=addendum_active,
                merchandise_paise=merchandise_paise,
                shipping_paise=shipping_paise,
                window_days=window_days,
                days_since_delivery=days_since_delivery,
                applied_rules=applied,
                overridden_rules=overridden,
                escalation_reason_code="WARRANTY_REPLACEMENT_REVIEW",
                summary=(
                    f"Order {order_id} has a verified defect at day {days_since_delivery}, outside the {window_days}-day "
                    f"cash refund window but within the {WARRANTY_DAYS}-day warranty. Human review required by Warranty Replacement Desk [POL-05 §1.1]."
                ),
            )
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="OUTSIDE_RETURN_WINDOW",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            window_days=window_days,
            days_since_delivery=days_since_delivery,
            applied_rules=applied,
            overridden_rules=overridden,
            summary=(
                f"Order {order_id} was delivered {days_since_delivery} days ago, exceeding the applicable "
                f"{window_days}-day return window [{' / '.join(applied)}]."
            ),
        )

    # ------------------------------------------------------------------
    # Dimension 6: Product Restrictions (Final Sale & Opened Electronics vs EU Law)
    # ------------------------------------------------------------------
    if category == "final_sale" and not is_verified_defect:
        add_applied("POL-01 §3.1")
        return PolicyDecision(
            order_id=order_id,
            reason_requested=reason,
            decision="DENIED",
            outcome_code="FINAL_SALE_NON_REFUNDABLE",
            policy_version=policy_version,
            addendum_applied=addendum_active,
            merchandise_paise=merchandise_paise,
            shipping_paise=shipping_paise,
            window_days=window_days,
            days_since_delivery=days_since_delivery,
            applied_rules=applied,
            overridden_rules=overridden,
            summary=f"Order {order_id} is a final-sale item and non-refundable for change of mind [POL-01 §3.1].",
        )

    eu_cooling_applied = False
    if category == "electronics" and opened and not is_verified_defect:
        if region == "EU" and days_since_delivery <= EU_COOLING_OFF_DAYS:
            eu_cooling_applied = True
            add_applied("POL-06 §2.1")
            add_overridden("POL-01 §3.2")
        else:
            add_applied("POL-01 §3.2")
            if region == "EU":
                add_applied("POL-06 §2.1")
            return PolicyDecision(
                order_id=order_id,
                reason_requested=reason,
                decision="DENIED",
                outcome_code="OPENED_ELECTRONICS_NON_REFUNDABLE",
                policy_version=policy_version,
                addendum_applied=addendum_active,
                merchandise_paise=merchandise_paise,
                shipping_paise=shipping_paise,
                window_days=window_days,
                days_since_delivery=days_since_delivery,
                applied_rules=applied,
                overridden_rules=overridden,
                summary=(
                    f"Order {order_id} is opened electronics in region {region} (day {days_since_delivery}) "
                    "and is non-refundable for change of mind [POL-01 §3.2]."
                ),
            )
    elif category == "electronics" and opened and is_verified_defect:
        add_overridden("POL-01 §3.2")

    # ------------------------------------------------------------------
    # Dimension 7 & 8: Fee Basis Points, Shipping Refund & Integer Paise Math
    # ------------------------------------------------------------------
    if is_verified_defect:
        fee_bps = 0
        shipping_refund_paise = shipping_paise
        add_applied("POL-07 §1.2", "POL-02 §1.2")
        if days_since_delivery > 14:
            add_overridden("ADD-2026-12 §1.1" if addendum_active else "POL-02 §1.1")
        add_overridden("POL-01 §2.1")
    elif eu_cooling_applied:
        fee_bps = 0
        shipping_refund_paise = 0
        add_applied("POL-06 §2.1", "POL-02 §1.2")
    elif tier == "ENTERPRISE":
        fee_bps = 0
        shipping_refund_paise = 0
        add_applied("POL-03 §2.1", "POL-02 §1.2")
        if days_since_delivery > 14:
            add_overridden("ADD-2026-12 §1.1" if addendum_active else "POL-02 §1.1")
    elif days_since_delivery <= 14:
        fee_bps = 0
        shipping_refund_paise = 0
        add_applied("POL-02 §1.1", "POL-02 §1.2")
    elif addendum_active:
        fee_bps = 1000  # 10% post-addendum
        shipping_refund_paise = 0
        add_applied("ADD-2026-12 §1.1", "POL-02 §1.2")
        add_overridden("POL-02 §1.1")
    else:
        fee_bps = 1500  # 15% pre-addendum base
        shipping_refund_paise = 0
        add_applied("POL-02 §1.1", "POL-02 §1.2")

    fee_paise = compute_fee_paise(merchandise_paise, fee_bps)
    refund_paise = min(total_paid_paise, (merchandise_paise - fee_paise) + shipping_refund_paise)

    cite_str = " ".join(f"[{r}]" for r in applied)
    fee_pct = fee_bps / 100.0
    ship_note = (
        f" + {format_inr(shipping_refund_paise)} shipping refund"
        if shipping_refund_paise > 0
        else " (shipping non-refundable)"
    )
    summary = (
        f"Order {order_id} is ELIGIBLE for refund (day {days_since_delivery} of {window_days}-day window): "
        f"{format_inr(merchandise_paise)} merchandise − {format_inr(fee_paise)} restocking fee ({fee_pct:g}%)"
        f"{ship_note} = {format_inr(refund_paise)} net refundable. {cite_str}"
    )

    overridden = [r for r in overridden if r not in applied]

    return PolicyDecision(
        order_id=order_id,
        reason_requested=reason,
        decision="ELIGIBLE",
        outcome_code="ELIGIBLE_FOR_REFUND",
        policy_version=policy_version,
        addendum_applied=addendum_active,
        merchandise_paise=merchandise_paise,
        shipping_paise=shipping_paise,
        fee_bps=fee_bps,
        fee_paise=fee_paise,
        shipping_refund_paise=shipping_refund_paise,
        refund_paise=refund_paise,
        window_days=window_days,
        days_since_delivery=days_since_delivery,
        planned_actions=["ISSUE_REFUND", "ESCALATE_IF_FAILED"],
        applied_rules=applied,
        overridden_rules=overridden,
        requires_human_approval=True,
        summary=summary,
    )


def evaluate_order(
    conn: sqlite3.Connection,
    order_id: str,
    reason: ReasonCode,
    *,
    as_of: date,
    policy_version: str = "2026-12-v1",
) -> Optional[PolicyDecision]:
    bundle = fetch_order_bundle(conn, order_id)
    if bundle is None:
        return None
    return evaluate_order_bundle(bundle, reason, as_of=as_of, policy_version=policy_version)
