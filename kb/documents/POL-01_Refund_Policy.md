---
doc_id: POL-01
title: Refund and Return Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Scope and Core Principle
OpsLedger governs all customer and staff refund requests for e-commerce orders settled in INR. All eligibility windows, account tier overrides, regional statutory exceptions, and refund amounts are evaluated deterministically from verified order records using the official operations calendar date. Customer chat statements or order notes never override written policy or verified database flags.

## §1.2 — Policy Resolution Order (Dimension Precedence)
When multiple operational policies apply to the same order, OpsLedger resolves each dimension independently in the following precedence order:
1. Payment Permission Hard Stops: Prior refunds (`POL-10 §1.1`), unpaid orders (`POL-10 §1.2`), fraud holds (`POL-04 §1.1`), active chargebacks (`POL-04 §1.1`), and high-value or velocity escalation limits (`POL-04 §1.2`).
2. Fulfilment Stage: Pre-dispatch cancellations (`POL-08 §1.1`) vs in-transit or lost shipments (`POL-08 §1.2`, `POL-09 §2.1`, `POL-09 §2.2`) vs post-delivery returns.
3. Regional Statutory Exceptions: Mandatory consumer cooling-off rights (`POL-06 §2.1`) override product-opening exclusions.
4. Verified Defect or Transit Damage Overrides: Verified defects (`POL-07 §1.2`) override restocking fees and shipping exclusions within the applicable return window.
5. Account Tier Entitlements: Enterprise tier return windows and fee waivers (`POL-03 §2.1`) override standard base and addendum restocking fees, but do not override fraud holds, prior-refund locks, or opened-electronics restrictions outside the EU.
6. Dated Policy Addenda: Effective-dated addenda (`ADD-2026-12`) partially replace base clauses strictly for orders whose `order_date` falls on or after the addendum effective date.
7. Base Refund and Restocking Policy (`POL-01`, `POL-02`).

## §2.1 — Standard Return Window and Shipping Treatment
Standard and Pro customers may return eligible delivered items within 30 calendar days of `delivered_date` (day 30 inclusive; day 31 onward is outside the return window and denied). Return age is calculated as `APP_TODAY - delivered_date`. Original shipping charges (typically ₹200.00) are non-refundable for change-of-mind returns.

## §3.1 — Final Sale Exclusion
Items categorized as `final_sale` (clearance, personalized, or non-returnable promotional items) are strictly non-refundable for change-of-mind requests.

## §3.2 — Opened Electronics Exclusion
For `IN` and `US` orders, items in category `electronics` that have `opened = true` are strictly non-refundable for change-of-mind returns, regardless of account tier. Opened electronics may only be refunded if `defect_verified = true` (`POL-07 §1.2`), `damaged_in_transit_verified = true` (`POL-07 §1.2`), or if covered by a mandatory regional cooling-off law (`POL-06 §2.1`). Defective electronics outside the return window are routed to Warranty Replacement (`POL-05 §1.1`).
