---
doc_id: POL-06
title: Regional Exceptions Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Supported Regions
OpsLedger operational policies explicitly cover orders in regions `IN` (India), `US` (United States), and `EU` (European Union). Questions about unsupported jurisdictions (such as Brazil, Japan, or customs duty reimbursement rules not documented here) must receive an honest "I don't know" and an escalation option.

## §2.1 — EU 14-Day Statutory Cooling-Off Override
Under the synthetic EU consumer protection rule for this operations desk, orders with `region = EU` may return **opened electronics** for change-of-mind within 14 calendar days of `delivered_date` (day 14 inclusive) with a **0% restocking fee**. This explicitly overrides the opened-electronics exclusion in `POL-01 §3.2`. Original shipping (`₹200.00`) remains non-refundable on change-of-mind returns. After day 14, opened electronics in the EU are no longer covered by this cooling-off override.
