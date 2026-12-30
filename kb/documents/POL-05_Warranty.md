---
doc_id: POL-05
title: Warranty and Replacement Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Post-Window Verified Defect Warranty Escalation
If an item has `defect_verified = true` and the return age exceeds the applicable cash-refund return window (day 31+ for Standard/Pro, or day 46+ for Enterprise), the order is ineligible for an automated cash refund. However, if the order is within the 365-day hardware warranty period from `delivered_date`, OpsLedger must route the ticket to the Warranty Replacement Desk (`ESCALATE`, `WARRANTY_REPLACEMENT_REVIEW`) rather than issuing a cash payout.

## §1.2 — Warranty Coverage Limits
Hardware warranty covers manufacturing defects verified by QA inspection. Accidental customer damage, cosmetic wear, or unverified claims are not eligible for automated warranty replacement.
