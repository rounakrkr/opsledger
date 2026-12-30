---
doc_id: POL-08
title: Order Cancellation Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — Pre-Dispatch Cancellation
Paid orders whose status is `PROCESSING` or `PACKED` (and shipment status is `PENDING` or `PACKED`, not yet handed to the carrier) are eligible for cancellation and a **100% refund of both merchandise and original shipping** (`0%` fee). Cancellation and refund execute as a disclosed compound operation requiring human approval: first the shipment is cancelled, then the refund is submitted to the payment gateway.

## §1.2 — In-Transit Cancellation Restriction
Once an order has status `IN_TRANSIT`, standard self-service cancellation is denied (`POL-08 §1.2`). The customer must wait for delivery and initiate a return, unless the shipment is confirmed `LOST` (`POL-09 §2.1`) or exceeds the carrier delivery SLA breach threshold (`POL-09 §2.2`).
