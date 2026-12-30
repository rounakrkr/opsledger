---
doc_id: POL-07
title: Damaged and Defective Goods Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Separation of Claim vs Verified Evidence
A customer requesting a refund with reason `DEFECTIVE` or `TRANSIT_DAMAGE` does not automatically prove a defect. OpsLedger checks trusted database verification flags (`orders.defect_verified` and `shipments.damaged_in_transit_verified`).

## §1.2 — Verified Defect and Verified Transit Damage Override
When `defect_verified = true` (for reason `DEFECTIVE`) OR `damaged_in_transit_verified = true` (for reason `TRANSIT_DAMAGE`) AND the return is within the applicable cash-refund window (30 days Standard/Pro; 45 days Enterprise — the `ADD-2026-12 §1.2` 15-day change-of-mind electronics cap does not apply to verified defects):
- Restocking fee is waived to **0%** (overriding `POL-02 §1.1` and `ADD-2026-12 §1.1`).
- Original shipping charges (`shipping_paise`) are **refunded in full** (overriding `POL-01 §2.1`).
- Opened electronics are permitted (overriding `POL-01 §3.2`).

## §1.3 — Unverified Defect or Damage Claim Escalation
If a customer requests `DEFECTIVE` or `TRANSIT_DAMAGE` but the trusted verification flag in the database is `false`, OpsLedger must **never** grant the 0% fee or shipping waiver automatically. The engine returns `ESCALATE` (`UNVERIFIED_DEFECT_REVIEW`) so a human agent can verify photo/QA evidence. If the customer later switches their request to `CHANGE_OF_MIND`, standard change-of-mind rules apply.
