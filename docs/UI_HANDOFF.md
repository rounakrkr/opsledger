# OpsLedger UI handoff

Build only `static/index.html`, `static/style.css` and `static/app.js`. Start FastAPI after creating the directory so it mounts `/static` and serves the page at `/`. [openapi.json](openapi.json) defines request bodies, response models, enums and errors. The running service exposes the same schema at `/openapi.json`. Keep the backend and recorded evals unchanged.

## Start and refresh

1. **Await one `POST /api/session` first**, with no body. Use same-origin requests throughout. The browser owns the HTTP-only `opsledger_sid` cookie. Keep the returned `session_id` in memory for comparing snapshots. Never log or display it.
2. Then load `GET /api/state`, `GET /api/metrics` and `GET /api/presets` in parallel. `GET /health` is a session-free infrastructure check. Show `app_today` (frozen policy clock), model, retrieval mode, Chaos toggle and Reset Sandbox. Proposal expiry uses actual UTC time.
3. Refresh state and metrics after chat, approval, rejection, escalation, reset and any uncertain result. Compare `state_version` **within the same session**. Ignore lower versions and discard responses from older request generations, including metrics and polls. A repeated chat response can contain an old snapshot.
4. On `POST /api/reset` disable duplicate resets, stop polls and discard old requests, dialogs, message IDs and caches. Adopt the returned new session ID, clear the version watermark and load fresh data even if the version decreased. A different session ID after another tab resets also requires reinitialization. Reset rotates the sandbox and cannot undo an operation already started.

## Chat and ledger

- On one mobile-friendly screen place chat and five presets beside a searchable orders ledger with refunds and escalations tabs. Render from `state.orders`, `refunds`, `escalations`, `proposals` and completed `messages`. Assistant messages carry a historical `response`. Join by ID to the latest ledger before enabling actions.
- Render messages, citations, excerpts, customer/carrier notes and tool arguments as plain text via `textContent`. Treat model output and trace JSON as untrusted. Use structured statuses and amounts for every decision. Format integer paise with `(paise / 100).toLocaleString('en-IN', {style: 'currency', currency: 'INR'})`. Leave policy math to Python.
- For each new send generate a fresh `client_message_id` with `crypto.randomUUID()`. Send one turn at a time. For a preset set the toggle from the preset and submit `POST /api/chat` with `{message: preset.prompt, chaos_mode: preset.chaos_mode, preset_id: preset.id, client_message_id}`. For typed text use the current toggle and omit `preset_id`.
- Save the entire sent payload. If the connection drops or chat returns **202 PROCESSING**, retry the identical payload with bounded backoff. The original `request_id` and `chat_trace_id` identify the same turn. Never append a duplicate bubble. Changed text, preset or Chaos requires a new ID.
- Show `message`, `warnings`, `grounding_blocked`, `citations[]`, `decision.applied_rules` and `overridden_rules` when present. `ANSWER`, `CLARIFICATION` and `DENIED` do not authorize a payment. A hypothetical decision may coexist with a previous pending proposal. Display any current pending card from the ledger separately.

## Proposal and human approval

`chat.proposal`, `state.proposals[]`, `GET /api/proposals/{id}` and the rejection result all use **ProposalSummary**. Use `id`, `order_id`, `reason`, `actions[]`, `status`, `execution_phase`, `outcome_code`, `attempts`, `gross_paise` (merchandise), `fee_paise`, `shipping_refund_paise`, `refund_paise`, `currency`, `applied_rules[]`, `overridden_rules[]`, `requires_approval`, `chaos_mode`, `idempotency_key`, `created_at`, `expires_at`, `chat_trace_id` and `approval_trace_id`.

- For `APPROVAL_REQUIRED` open a review modal only for a live `PENDING` proposal matching `state.conversation_state.pending_proposal_id`. Display the frozen **proposal.chaos_mode** and all actions in order, including any irreversible shipment cancellation before payment. The global toggle affects future chat turns only.
- An explicit Confirm click sends `POST /api/proposals/{id}/approve` with no body. An explicit Reject sends `POST /api/proposals/{id}/reject` with no body. Closing the modal leaves the proposal pending. Disable both buttons while submitting.
- Approval returns **ApprovalResponse** with `proposal_id`. For **202 EXECUTING** poll `GET /api/proposals/{id}` with bounded backoff until terminal, then refresh state. GET observes the operation. If it stays stuck beyond the 60-second lease, offer a user-triggered retry of the same approval ID. After a terminal response a user-triggered replay can demonstrate `replayed: true`. Never stage a replacement to retry a payment.
- For **200 SUCCEEDED** display the refund receipt and gateway ID. Chaos ORD-9001 succeeds on attempt 3 with one refund. For **200 ESCALATED** display a prominent warning. Chaos ORD-9002 returns `CANCELLED_REFUND_ESCALATED`, shipment `CANCELLED`, refund `UNCONFIRMED`, null refund ID, three attempts, an idempotency key and an automatic escalation ID. Show the proposed amount separately from settled money. On refresh join receipts/tickets on `proposal_id`.
- Disable confirmation for `EXECUTING`, `SUCCEEDED`, `REJECTED`, `SUPERSEDED`, `EXPIRED`, `ESCALATED` and `FAILED`.

## Standalone review

`REVIEW_REQUIRED` or `ABSTAIN` can offer human review. Show a confirmation button only if `escalation_required` and `proposed_escalation_topic` are present and no matching ticket exists. Display “Human review required” until confirmed. A user click sends `POST /api/escalations` with the exact offer.

```js
const body = {
  chat_trace_id: chat.chat_trace_id,
  topic: chat.proposed_escalation_topic,
  order_id: chat.decision?.order_id ?? null
}
```

Keep general questions unlinked even with a previous active order. Display the returned `escalation_id` and refresh the ledger. Repeated confirmation returns the same ticket with `replayed: true`. For an existing `ESCALATED` outcome show the recorded ticket directly. The approved compound workflow handles its own failure escalation.

## Trace drawer and telemetry

Use `GET /api/traces/{trace_id}` with `chat_trace_id` for agent steps and `approval_trace_id` for execution steps once available. The approval response's `trace_id` identifies the current HTTP attempt, which can differ on replay. Render `events` in returned order, including timings, tool inputs/outputs, grounding, retry backoff and reconciliation. `KB_RETRIEVAL.details.hits[]` includes `section_id`, `excerpt`, `bm25_score`, nullable `cosine_score` and combined `score`. Show `effective_mode` and any fallback reason. Use `chat.metrics.retrieval_mode` for each turn.

`/api/metrics` counts completed chat turns as `tickets`. Show `p50_latency_ms`, `p95_latency_ms`, average tokens and estimated USD/INR model costs. These estimates differ from the process-wide daily provider-call cap, which includes embedding attempts and retries. Run as one worker for the demo. Restarting resets the in-memory counters.

## HTTP failures

Read `detail.code` and `detail.message` for application errors. FastAPI validation (422) uses an array in `detail`.

| Status | UI action |
| --- | --- |
| 400 SESSION_REQUIRED / 410 SESSION_EXPIRED | Stop pending actions and offer a fresh sandbox. Never replay old approvals in a new session. |
| 404 | Close the missing resource and refresh the ledger. |
| 409 | Close stale dialogs and refresh. For TURN_IN_PROGRESS wait for the chat to complete. For STALE_AGENT_TURN or PROPOSAL_STALE review current intent. For CLIENT_MESSAGE_ID_CONFLICT or MESSAGE_FAILED use a fresh ID for a new send. |
| 429 | Pause after RATE_LIMITED. Stop retries for BUDGET_EXHAUSTED. |
| 503 | Refresh state before retrying. For a failed chat use a fresh ID. For uncertain approval inspect the original proposal. |
