---
doc_id: POL-10
title: Payments, Idempotency and Failure Recovery Policy
effective_date: 2026-01-01
policy_version: 2026-12-v1
---

## §1.1 — One Refund Per Order Rule
Each order may receive at most **one** automated refund in v1 (partial or split multi-tranche refunds are out of scope for automated execution). If the `refunds` ledger already contains a `COMPLETED` refund for an order, any further refund request is **DENIED**. If a historical `PARTIAL_LEGACY` refund exists, automated refunding is blocked and the case must **ESCALATE** for manual accounting reconciliation.

## §1.2 — Unpaid Orders and Capture Cap
Orders with `payment_status = UNPAID` cannot be refunded (`DENIED`). No calculated refund may ever exceed `orders.total_paid_paise`.

## §2.1 — Idempotency Keys, Retries and Partial-Failure Recovery
Every refund execution uses a deterministic idempotency key (`refund:{order_id}`) paired with a canonical parameter fingerprint (`order_id`, `amount_paise`, `currency`).
- Transient payment gateway `503` errors are retried in backend code up to 3 total attempts with exponential backoff (`250 ms`, `500 ms`) using the exact same idempotency key.
- Gateway `504` timeouts are treated as **uncertain outcomes**, never assumed failed: before any retry, the backend reconciles the payment gateway ledger by the original idempotency key. If a committed transaction is found, OpsLedger finalizes the single local refund without recharging.
- If a compound cancellation cancels the shipment (`CANCELLED`) and the refund still fails after all bounded retries, OpsLedger marks the order `CANCELLED_REFUND_ESCALATED`, creates a durable escalation ticket, records zero local refund rows, and reports the exact partial state to the user.
