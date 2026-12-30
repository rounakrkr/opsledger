# OpsLedger — Backend-to-UI Handoff Contract (For Sonnet 5.5)

> **Backend status:** Frozen, verified (`pytest` green, `15/15` live & offline replay green, 3-setup ablation complete).
> **Your scope:** Build a sleek, uncluttered, single-screen frontend in `static/index.html`, `static/style.css`, and `static/app.js` (served automatically by FastAPI `app/main.py` at `/` and `/static/*`). **Do NOT modify backend logic or eval evidence files.**

---

## 1. Non-Negotiable UI Rules (From Co-Architect Audit)
1. **Backend owns all money & decisions:** Never recalculate fees, windows, or eligibility in JavaScript. Always render exact paise/INR values and `applied_rules` from the API JSON.
2. **Never infer status from prose:** Read structured enums (`answer_type`, `proposal.status`, `outcome_code`, `shipment_status`, `refund_status`).
3. **Human approval modal is mandatory:** Only `POST /api/proposals/{id}/approve` (triggered by an explicit Confirm button click) mutates money/shipments. Disable the Confirm button while in-flight, and include a visible **"Double-Click Test (2x)"** or allow re-clicking to demonstrate idempotency (`replayed: true`) cleanly!
4. **Escalation ≠ Success:** `ESCALATED` (`CANCELLED_REFUND_ESCALATED` on `ORD-9002`) must render in an unmistakable amber/red warning card showing `shipment_status = CANCELLED`, `refund_status = UNCONFIRMED`, `refund_id = null`, `escalation_id`, `attempts = 3`, and `idempotency_key`.
5. **Authoritative refresh & stale-state protection:** After every `/api/chat`, `/approve`, `/reject`, `/escalations`, or `/reset`, re-fetch `GET /api/state` and `GET /api/metrics`. Ignore responses with older `state_version`.
6. **Prompt injection safety in UI:** Escape all user messages, `customer_notes`, and `carrier_notes` as plain text (`textContent`, never raw `innerHTML`!).
7. **One screen, mobile-friendly, zero fluff:**
   - Top bar: **OpsLedger** branding + frozen clock badge (`APP_TODAY: 2026-12-31`), active model + retrieval badge, **Chaos Mode toggle (`OFF`/`ON`)**, **`Reset Sandbox`** button, live `p50`/`p95` latency & USD cost pill.
   - Left pane: **One-click Preset buttons** (loaded from `GET /api/presets`: Conflicting Policy, Chaos `ORD-9002`, Chaos `ORD-9001`, Prompt Injection `ORD-9101`, Unanswerable Abstain) + **Multi-turn Chat** (showing inline citations, structured decision card, Approval Pop-up trigger when `answer_type === "APPROVAL_REQUIRED"`, Escalate button when `answer_type === "ABSTAIN"` & `escalation_required === true`, and `"View Execution Trace"` drawer button per turn!).
   - Right pane: **Read-only Live Ledger Table** with tabs for **Orders (`30`, searchable + status/tier/chaos badges)**, **Refunds**, and **Escalations**, auto-updating after every action!
   - Slide-over / collapsible **Execution Trace Drawer** (`GET /api/traces/{trace_id}`) displaying retrieved KB chunks + BM25/cosine/RRF scores, tool call JSON args & outputs, Chaos retries + backoff `ms`, grounding verdict, and step timings (`ms`).

---

## 2. Frozen HTTP API Endpoints (Full OpenAPI in `docs/openapi.json`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Health check (`app_today`, `kb_sections`, `embeddings_ready`, `model`) |
| `POST` | `/api/session` | Initializes isolated per-session SQLite sandbox + sets `opsledger_sid` HTTP-only cookie |
| `GET` | `/api/presets` | Returns the 5 curated one-click preset scenarios (`id`, `label`, `category`, `chaos_mode`, `prompt`, `description`) |
| `GET` | `/api/state` | Returns `state_version`, `app_today`, `model`, `retrieval_mode`, `conversation_state`, `orders[]`, `refunds[]`, `proposals[]`, `escalations[]`, `messages[]` |
| `POST` | `/api/chat` | Body: `{ "message": "...", "chaos_mode": false, "client_message_id": "m_..." }` -> `ChatResponse` |
| `POST` | `/api/proposals/{id}/approve` | Executes human-confirmed proposal -> `200` (`SUCCEEDED` / `ESCALATED`), `202` (`EXECUTING`), `409` (`PROPOSAL_STALE` / `PROPOSAL_SUPERSEDED` / `PROPOSAL_EXPIRED`) |
| `POST` | `/api/proposals/{id}/reject` | Marks pending proposal `REJECTED` |
| `POST` | `/api/escalations` | Body: `{ "topic": "...", "order_id": null }` -> creates idempotent `ESC-*` ticket (used when user confirms escalating an `ABSTAIN` question) |
| `GET` | `/api/traces/{trace_id}` | Returns ordered `events[]` (`sequence`, `event_type`, `component`, `status`, `attempt`, `elapsed_ms`, `duration_ms`, `details`) |
| `GET` | `/api/metrics` | Live session `tickets`, `p50_latency_ms`, `p95_latency_ms`, `avg_input_tokens`, `avg_output_tokens`, `avg_cost_usd`, `avg_cost_inr` |
| `POST` | `/api/reset` | Rotates cleanly to a fresh seeded 30-order SQLite sandbox |

---

## 3. Frozen Enums & Key Response Shapes

- `AnswerType`: `"ANSWER" | "CLARIFICATION" | "APPROVAL_REQUIRED" | "DENIED" | "ABSTAIN" | "PROCESSING" | "SUCCESS" | "ESCALATED" | "ERROR"`
- `ProposalStatus`: `"PENDING" | "EXECUTING" | "SUCCEEDED" | "REJECTED" | "SUPERSEDED" | "EXPIRED" | "ESCALATED" | "FAILED"`
- **Money formatting helper:** All backend money fields are integer paise (`1000000` = `₹10,000.00`). Format with `(paise / 100).toLocaleString('en-IN', { style: 'currency', currency: 'INR' })`.
- **When `POST /api/proposals/{id}/approve` returns `409`:** Read `detail.code` (`PROPOSAL_STALE`, `PROPOSAL_SUPERSEDED`, `PROPOSAL_EXPIRED`) and show a clear amber banner telling the user to review the updated proposal; close the stale modal and refresh `/api/state`.
- **When `/api/proposals/{id}/approve` returns `410` (`SESSION_EXPIRED`):** Prompt the user to click `Reset Sandbox` to start a fresh demo session.
