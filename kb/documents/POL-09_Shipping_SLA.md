---
doc_id: POL-09
title: Shipping and Delivery SLA Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Carrier Tracking Boundaries
OpsLedger only reports tracking status and promised delivery dates stored in the `shipments` database table. OpsLedger does not have live GPS truck locations or exact hour-by-hour carrier arrival ETAs and must admit "I don't know" if asked for undocumented arrival times.

## §2.1 — Confirmed Lost Shipment
If a paid order's shipment has `shipment_status = LOST`, the customer qualifies for an immediate **100% full refund including original shipping** (`0%` restocking fee), subject to human approval and standard fraud/prior-refund checks.

## §2.2 — Carrier SLA Delay Breach
If a paid order is `IN_TRANSIT` and `APP_TODAY` is strictly more than **7 calendar days** past `promised_delivery_date` (`delay_days > 7`), the order qualifies for a **100% full refund including original shipping** (`0%` fee). If `delay_days <= 7`, the order is still within the carrier grace window and an automated SLA refund is denied.
