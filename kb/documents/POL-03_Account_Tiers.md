---
doc_id: POL-03
title: Account Tier Rules
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Trusted Tier Source
Account tiers (`STANDARD`, `PRO`, `ENTERPRISE`) are read strictly from the `accounts` database table. Customer assertions in chat messages or order notes claiming a higher tier are ignored.

## §2.1 — Enterprise Tier Entitlements
Accounts with tier `ENTERPRISE` receive two explicit overrides over `POL-01 §2.1`, `POL-02 §1.1`, and `ADD-2026-12`:
- Extended return window of 45 calendar days from `delivered_date` (day 45 inclusive; day 46 onward is denied), including unopened electronics.
- Full restocking fee waiver (`0%` / `0 bps`) on all eligible change-of-mind returns throughout the 45-day window.
Original shipping (`₹200.00`) remains non-refundable on Enterprise change-of-mind returns unless the item has a verified defect or transit damage (`POL-07 §1.2`). Enterprise tier does not override fraud holds (`POL-04 §1.1`), final-sale exclusions (`POL-01 §3.1`), or opened-electronics restrictions in `IN`/`US` (`POL-01 §3.2`).

## §2.2 — Standard and Pro Tier Rules
Accounts with tier `STANDARD` or `PRO` follow the base return window (`POL-01 §2.1`), base restocking schedule (`POL-02 §1.1`), and any applicable dated addendum (`ADD-2026-12`) based on `order_date`.
