---
doc_id: POL-02
title: Restocking and Handling Fees
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Base Restocking Fee Schedule
For delivered change-of-mind returns:
- Days 0 through 14 after `delivered_date` (day 14 inclusive): 0% restocking fee.
- Days 15 through 30 after `delivered_date` (after day 14): 15% restocking fee deducted from the eligible merchandise subtotal (`item_price_paise`).
Note: This base 15% rate is partially replaced to 10% for orders with `order_date >= 2026-12-01` under `ADD-2026-12 §1.1`, and waived to 0% for Enterprise accounts (`POL-03 §2.1`) or verified defective/damaged goods (`POL-07 §1.2`).

## §1.2 — Integer Paise Calculation and Rounding
All monetary arithmetic is computed in integer paise (`1 INR = 100 paise`) and basis points (`1% = 100 bps`). Restocking fees use deterministic half-up integer rounding:
`fee_paise = (merchandise_paise * fee_bps + 5000) // 10000`
`refund_paise = (merchandise_paise - fee_paise) + shipping_refund_paise`
The refund amount can never exceed `total_paid_paise`.
