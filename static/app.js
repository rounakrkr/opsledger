const $ = (id) => document.getElementById(id);

const CHAT_BACKOFF_MS = [1000, 2000, 3000, 5000, 8000, 13000, 21000, 30000, 30000, 30000];
const POLL_BACKOFF_MS = [500, 1000, 2000, 3000, 5000, 8000, 10000, 10000, 10000, 10000, 10000];
const LEASE_MS = 60000;

const ANSWER_LABELS = {
  ANSWER: ['Answer', 'plain'],
  CLARIFICATION: ['Needs detail', 'plain'],
  APPROVAL_REQUIRED: ['Approval required', 'warn'],
  REVIEW_REQUIRED: ['Human review required', 'warn'],
  DENIED: ['Denied by policy', 'bad'],
  ABSTAIN: ['Not in policy', 'warn'],
  PROCESSING: ['Processing', 'plain'],
  SUCCESS: ['Completed', 'good'],
  ESCALATED: ['Escalated to a human', 'bad'],
  ERROR: ['Error', 'bad'],
};

const STATUS_TONE = {
  PENDING: 'warn', EXECUTING: 'info', SUCCEEDED: 'good', REJECTED: 'plain',
  SUPERSEDED: 'plain', EXPIRED: 'plain', ESCALATED: 'bad', FAILED: 'bad',
};

const ACTION_TEXT = {
  CANCEL_SHIPMENT: 'Cancel the shipment',
  REFUND_PAYMENT: 'Refund the payment',
  ISSUE_REFUND: 'Refund the payment',
  REFUND: 'Refund the payment',
  ESCALATE_IF_FAILED: 'If payment cannot be confirmed, open a human ticket',
};

const view = { tab: 'orders', query: '', chaos: false, open: new Set() };
let session = freshSession(0);
let presets = [];
let resetting = false;

function freshSession(generation) {
  return {
    generation,
    abort: new AbortController(),
    id: null,
    info: null,
    data: null,
    metrics: null,
    version: -1,
    refreshSeq: 0,
    stateSeq: 0,
    metricsSeq: 0,
    turn: null,
    failed: null,
    dead: false,
    budgetOut: false,
    cooldownUntil: 0,
    receipts: new Map(),
    replays: new Map(),
    tickets: new Map(),
    polls: new Set(),
    stuck: new Set(),
    busy: new Set(),
    notes: new Map(),
    dialogId: null,
    traceSeq: 0,
  };
}

function nextGeneration() {
  session.abort.abort();
  session = freshSession(session.generation + 1);
  closeDialogs();
}

/* ---------- DOM and formatting ---------- */

function h(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props ?? {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false && c !== ''));
  return node;
}

const money = (paise) => (Number(paise) / 100).toLocaleString('en-IN', {
  style: 'currency', currency: 'INR', minimumFractionDigits: 2,
});
const human = (code) => String(code ?? '').replaceAll('_', ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
const duration = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)} s` : `${Math.round(ms)} ms`);
const clock = (iso) => new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const chip = (text, tone = 'plain') => h('span', { class: `chip ${tone}` }, text);
const stamp = (status) => h('span', { class: `stamp ${STATUS_TONE[status] ?? 'plain'}` }, human(status));
const mono = (text) => h('code', {}, String(text ?? 'none'));

function richText(text) {
  return String(text).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((part) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return h('b', {}, richText(part.slice(2, -2)));
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) return h('code', {}, part.slice(1, -1));
    return part;
  });
}

function pairs(rows, cls = 'pairs') {
  return h('dl', { class: cls }, rows.filter(Boolean).map(([label, value, rowClass]) =>
    h('div', { class: rowClass }, h('dt', {}, label), h('dd', {}, value))));
}

function ruleList(label, rules, tone) {
  if (!rules?.length) return null;
  return h('p', { class: 'rules' }, h('span', {}, label), rules.map((r) => chip(r, tone)));
}

function disclosure(key, summary, ...body) {
  const node = h('details', { 'data-key': key, open: view.open.has(key) },
    h('summary', { 'data-focus': key }, summary), ...body);
  node.addEventListener('toggle', () => (node.open ? view.open.add(key) : view.open.delete(key)));
  return node;
}

function toast(message, tone = 'plain') {
  const node = h('p', { class: `toast ${tone}` }, message);
  $('toasts').append(node);
  setTimeout(() => node.remove(), tone === 'bad' ? 8000 : 5000);
}

/* ---------- HTTP ---------- */

class Stale extends Error {}

class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function api(method, url, body) {
  const { generation, abort } = session;
  let response;
  let data = null;
  try {
    response = await fetch(url, {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      signal: abort.signal,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    data = await response.json().catch(() => null);
  } catch {
    if (generation !== session.generation) throw new Stale();
    throw new ApiError(0, 'NETWORK', 'The connection dropped before the server answered.');
  }
  if (generation !== session.generation) throw new Stale();
  if (!response.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail)
      ? detail.map((d) => d.msg).join('. ')
      : detail?.message ?? `The server returned ${response.status}.`;
    throw new ApiError(response.status, Array.isArray(detail) ? 'VALIDATION' : detail?.code ?? null, message);
  }
  if (data === null) throw new ApiError(0, 'NETWORK', 'The server reply was incomplete.');
  return { status: response.status, data };
}

async function handleError(error) {
  if (error instanceof Stale) return;
  if (!(error instanceof ApiError)) {
    console.error(error);
    toast('Something went wrong in the page. Reload to continue.', 'bad');
    return;
  }
  if (error.status === 410 || error.code === 'SESSION_REQUIRED') {
    session.dead = true;
    session.turn = null;
    session.polls.clear();
    closeDialogs();
    render();
    return;
  }
  if (error.code === 'BUDGET_EXHAUSTED') session.budgetOut = true;
  if (error.code === 'RATE_LIMITED') {
    session.cooldownUntil = Date.now() + 60000;
    setTimeout(render, 60100);
  }
  toast(error.message, 'bad');
  if (error.status === 404 || error.status === 409) closeDialogs();
  if ([404, 409, 503, 0].includes(error.status)) await refresh();
  else render();
}

/* ---------- Session and refresh ---------- */

async function boot() {
  try {
    const { data } = await api('POST', '/api/session');
    session.id = data.session_id;
    session.info = data;
    await load();
  } catch (error) {
    if (error instanceof Stale) return;
    showBanner(`Could not open a sandbox. ${error.message}`, 'Try again', () => { hideBanner(); boot(); });
  }
}

async function load() {
  const [state, metrics, list] = await Promise.all([
    api('GET', '/api/state'),
    api('GET', '/api/metrics'),
    api('GET', '/api/presets'),
  ]);
  presets = list.data;
  session.id = state.data.session_id;
  session.info = state.data;
  session.data = state.data;
  session.version = state.data.state_version;
  session.metrics = metrics.data;
  render({ stick: true });
  resumePolls();
}

async function refresh() {
  const current = session;
  const seq = ++current.refreshSeq;
  const [state, metrics] = await Promise.allSettled([api('GET', '/api/state'), api('GET', '/api/metrics')]);
  if (current !== session) return false;
  if (state.status === 'fulfilled') {
    const data = state.value.data;
    if (data.session_id !== current.id) {
      toast('The sandbox was reset in another tab. Loading the new one.', 'warn');
      nextGeneration();
      await load().catch(handleError);
      return false;
    }
    if (seq > current.stateSeq && data.state_version >= current.version) {
      current.stateSeq = seq;
      current.version = data.state_version;
      current.data = data;
      current.info = data;
    }
  }
  if (metrics.status === 'fulfilled' && seq > current.metricsSeq) {
    current.metricsSeq = seq;
    current.metrics = metrics.value.data;
  }
  const failure = [state, metrics].find((r) => r.status === 'rejected')?.reason;
  if (failure?.status === 410 || failure?.code === 'SESSION_REQUIRED') {
    await handleError(failure);
    return false;
  }
  if (failure && !(failure instanceof Stale)) toast(`Ledger refresh failed. ${failure.message}`, 'bad');
  render();
  resumePolls();
  return state.status === 'fulfilled';
}

async function resetSandbox() {
  if (resetting) return;
  resetting = true;
  nextGeneration();
  hideBanner();
  $('messageInput').value = '';
  view.open.clear();
  view.chaos = false;
  render();
  try {
    const { data } = await api('POST', '/api/reset');
    session.id = data.session_id;
    await load();
    toast('Fresh sandbox loaded.', 'good');
  } catch (error) {
    if (!(error instanceof Stale)) {
      toast(`Reset failed. ${error.message}`, 'bad');
      await load().catch(() => boot());
    }
  } finally {
    resetting = false;
    render();
  }
}

/* ---------- Chat ---------- */

function canSend() {
  return Boolean(session.data) && !session.dead && !session.budgetOut && !resetting
    && Date.now() >= session.cooldownUntil && (!session.turn || session.turn.done);
}

function sendMessage(message, chaosMode, presetId) {
  if (!canSend()) return;
  const payload = { message, chaos_mode: chaosMode, client_message_id: crypto.randomUUID() };
  if (presetId) payload.preset_id = presetId;
  session.failed = null;
  session.turn = { payload, phase: 'Checking policy and order records', done: false, stalled: false, traceId: null, response: null };
  if ($('messageInput').value.trim() === message) $('messageInput').value = '';
  render({ stick: true });
  runTurn(session.turn);
}

async function runTurn(turn) {
  const current = session;
  turn.stalled = false;
  for (let attempt = 0; ; attempt += 1) {
    try {
      const { status, data } = await api('POST', '/api/chat', turn.payload);
      turn.traceId = data.chat_trace_id;
      if (status !== 202) return await finishTurn(turn, data);
      turn.phase = 'Still processing on the server';
    } catch (error) {
      if (error instanceof Stale) return;
      const retryable = error.status === 0 || error.code === 'TURN_IN_PROGRESS' || (error.status >= 500 && !error.code);
      if (!retryable) return failTurn(turn, error);
      turn.phase = 'Connection interrupted. Retrying the same message';
    }
    if (current !== session || session.turn !== turn) return;
    if (attempt >= CHAT_BACKOFF_MS.length) break;
    render();
    await sleep(CHAT_BACKOFF_MS[attempt]);
    if (current !== session || session.turn !== turn) return;
  }
  turn.stalled = true;
  turn.phase = 'No answer yet';
  render({ stick: true });
}

async function finishTurn(turn, response) {
  const current = session;
  turn.response = response;
  turn.done = true;
  await refresh();
  if (current !== session) return;
  render({ stick: true });
  if (response.answer_type === 'APPROVAL_REQUIRED' && response.proposal) openApproval(response.proposal.id);
}

async function failTurn(turn, error) {
  if (session.turn !== turn) return;
  session.turn = null;
  session.failed = { ...turn.payload, reason: error.message };
  const input = $('messageInput');
  if (!input.value.trim()) input.value = turn.payload.message;
  await handleError(error);
  render({ stick: true });
}

/* ---------- Proposals ---------- */

const findProposal = (id) => session.data?.proposals.find((p) => p.id === id) ?? null;
const findOrder = (id) => session.data?.orders.find((o) => o.order_id === id) ?? null;
const isExpired = (p) => Date.now() >= Date.parse(p.expires_at);

function isActionable(p) {
  return Boolean(p) && !session.dead && p.status === 'PENDING' && !isExpired(p)
    && session.data.conversation_state.pending_proposal_id === p.id;
}

function receiptFor(p) {
  const response = session.receipts.get(p.id);
  const refund = session.data.refunds.find((r) => r.proposal_id === p.id);
  const ticket = session.data.escalations.find((e) => e.proposal_id === p.id);
  return {
    refundId: refund?.refund_id ?? response?.refund_id ?? null,
    gatewayId: refund?.gateway_txn_id ?? response?.gateway_txn_id ?? null,
    settledPaise: refund?.amount_paise ?? response?.refund_paise ?? 0,
    escalationId: ticket?.escalation_id ?? response?.escalation_id ?? null,
    message: response?.message ?? ticket?.summary ?? null,
    shipment: response?.shipment_status ?? findOrder(p.order_id)?.shipment_status ?? null,
    refundStatus: response?.refund_status ?? refund?.status ?? (p.status === 'ESCALATED' ? 'UNCONFIRMED' : null),
  };
}

function openApproval(id) {
  if (!isActionable(findProposal(id))) return;
  openProposal(id);
}

function openProposal(id) {
  if (!findProposal(id)) return;
  session.dialogId = id;
  renderDialog();
  const dialog = $('approveDialog');
  if (!dialog.open) dialog.showModal();
}

function closeDialogs() {
  for (const id of ['approveDialog', 'traceDialog']) if ($(id).open) $(id).close();
  session.dialogId = null;
}

async function approve(id, { replay = false } = {}) {
  const current = session;
  if (current.busy.has(id) || current.dead) return;
  current.busy.add(id);
  current.notes.delete(id);
  render();
  try {
    if (!replay) {
      if (!await refresh() || current !== session) return;
      if (!isActionable(findProposal(id)) && !current.stuck.has(id)) {
        toast('This proposal is no longer pending, so nothing was sent.', 'warn');
        return;
      }
    }
    const { data } = await api('POST', `/api/proposals/${encodeURIComponent(id)}/approve`);
    current.stuck.delete(id);
    if (replay) {
      const count = (current.replays.get(id)?.count ?? 0) + 1;
      current.replays.set(id, { ...data, count });
    } else {
      if (data.status !== 'EXECUTING') current.receipts.set(id, data);
    }
    await refresh();
    if (data.status === 'EXECUTING') pollProposal(id);
  } catch (error) {
    if (error instanceof Stale) return;
    if (error.status === 0 || error.status >= 500) await reconcileApproval(id);
    else await handleError(error);
  } finally {
    current.busy.delete(id);
    if (current === session) render();
  }
}

async function reconcileApproval(id) {
  await refresh();
  try {
    const { data } = await api('GET', `/api/proposals/${encodeURIComponent(id)}`);
    if (data.status === 'EXECUTING') {
      session.notes.set(id, 'The result is uncertain. Watching the original proposal.');
      pollProposal(id);
    } else if (data.status === 'PENDING') {
      session.notes.set(id, 'The approval did not reach the server. The proposal is still pending.');
    } else {
      await refresh();
    }
  } catch (error) {
    if (error instanceof Stale) return;
    session.notes.set(id, 'The result is uncertain. Reload the ledger before acting again.');
  }
}

async function reject(id) {
  const current = session;
  if (current.busy.has(id)) return;
  current.busy.add(id);
  render();
  try {
    await api('POST', `/api/proposals/${encodeURIComponent(id)}/reject`);
    closeDialogs();
    toast('Proposal rejected. Nothing was paid.');
    await refresh();
  } catch (error) {
    await handleError(error);
  } finally {
    current.busy.delete(id);
    if (current === session) render();
  }
}

function resumePolls() {
  for (const p of session.data?.proposals ?? []) {
    if (p.status === 'EXECUTING' && !session.stuck.has(p.id)) pollProposal(p.id);
  }
}

async function pollProposal(id) {
  const current = session;
  if (current.polls.has(id)) return;
  current.polls.add(id);
  const started = Date.now();
  for (let i = 0; current === session && !current.dead; i += 1) {
    await sleep(POLL_BACKOFF_MS[Math.min(i, POLL_BACKOFF_MS.length - 1)]);
    if (current !== session) return;
    try {
      const { data } = await api('GET', `/api/proposals/${encodeURIComponent(id)}`);
      if (data.status !== 'EXECUTING') {
        current.polls.delete(id);
        current.stuck.delete(id);
        await refresh();
        return;
      }
    } catch (error) {
      if (error instanceof Stale) return;
      if (error.status === 404 || error.status === 410 || error.code === 'SESSION_REQUIRED') {
        current.polls.delete(id);
        await handleError(error);
        return;
      }
    }
    if (Date.now() - started > LEASE_MS) {
      current.polls.delete(id);
      current.stuck.add(id);
      render();
      return;
    }
  }
}

/* ---------- Escalations ---------- */

function ticketFor(response) {
  const known = session.tickets.get(response.chat_trace_id);
  if (known) return known;
  const orderId = response.decision?.order_id ?? null;
  const reason = response.escalation_reason_code || 'KNOWLEDGE_GAP_ESCALATION';
  const match = session.data.escalations.find((e) => (orderId
    ? e.order_id === orderId && (e.proposal_id || e.reason_code === reason)
    : !e.order_id && e.summary === response.proposed_escalation_topic));
  if (match) return match;
  return response.escalation_id ? { escalation_id: response.escalation_id } : null;
}

async function requestReview(response) {
  const current = session;
  const key = response.chat_trace_id;
  if (current.busy.has(key)) return;
  current.busy.add(key);
  render();
  try {
    const { data } = await api('POST', '/api/escalations', {
      chat_trace_id: response.chat_trace_id,
      topic: response.proposed_escalation_topic,
      order_id: response.decision?.order_id ?? null,
    });
    current.tickets.set(key, data);
    toast(data.replayed ? `Ticket ${data.escalation_id} already existed (replayed: true).` : `Ticket ${data.escalation_id} created.`, 'good');
    await refresh();
  } catch (error) {
    await handleError(error);
  } finally {
    current.busy.delete(key);
    if (current === session) render();
  }
}

/* ---------- Rendering: header, presets, banner ---------- */

function showBanner(message, action, onClick) {
  const banner = $('banner');
  banner.replaceChildren(h('p', {}, message), h('button', { type: 'button', class: 'btn', onclick: onClick }, action));
  banner.hidden = false;
}

function hideBanner() {
  $('banner').hidden = true;
}

function renderHeader() {
  const info = session.info;
  $('facts').replaceChildren(...[
    ['Policy date', info?.app_today],
    ['Model', info?.model],
    ['Retrieval', info?.retrieval_mode],
  ].map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', { title: v }, v ?? 'loading'))));
  $('chaosToggle').checked = view.chaos;
  const reset = $('resetBtn');
  reset.disabled = resetting;
  reset.textContent = resetting ? 'Resetting…' : 'Reset sandbox';

  const m = session.metrics;
  $('metricsSummary').textContent = m?.tickets
    ? `Per chat turn: ${m.tickets} completed, p50 ${duration(m.p50_latency_ms)}, p95 ${duration(m.p95_latency_ms)}, total ${money(Math.round(m.total_cost_inr * 100))}`
    : 'Per-chat-turn metrics: no completed turns yet';
  $('metrics').replaceChildren(...(m ? [
    ['Tickets (completed turns)', m.tickets],
    ['p50 latency', duration(m.p50_latency_ms)],
    ['p95 latency', duration(m.p95_latency_ms)],
    ['Avg input tokens', m.avg_input_tokens.toLocaleString('en-IN')],
    ['Avg output tokens', m.avg_output_tokens.toLocaleString('en-IN')],
    ['Avg cost (USD)', `$${m.avg_cost_usd.toFixed(6)}`],
    ['Total cost (USD)', `$${m.total_cost_usd.toFixed(6)}`],
    ['Total cost (INR)', `₹${m.total_cost_inr.toFixed(4)}`],
  ].map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, String(v)))) : []));

  if (session.dead) showBanner('This sandbox session has ended. Old approvals will not be replayed.', 'Reset sandbox', resetSandbox);
}

function usePreset(preset) {
  if (!canSend()) return;
  view.chaos = preset.chaos_mode;
  setView('chat');
  sendMessage(preset.prompt, preset.chaos_mode, preset.id);
}

function presetButton(preset, detailed) {
  return h('button', {
    type: 'button',
    class: `preset ${preset.category}`,
    title: preset.description,
    disabled: !canSend(),
    'data-focus': `preset-${detailed ? 'full-' : ''}${preset.id}`,
    onclick: () => usePreset(preset),
  }, h('strong', {}, preset.label),
  detailed ? h('span', {}, preset.description) : null,
  detailed && preset.chaos_mode ? h('em', {}, 'Turns chaos mode on') : null);
}

function renderComposer() {
  $('presets').replaceChildren(...presets.map((p) => presetButton(p, false)));
  $('sendBtn').disabled = !canSend();
  let note = view.chaos ? 'Chaos mode is on for your next message.' : '';
  if (session.budgetOut) note = 'The daily demo budget is used up. Your text is kept.';
  else if (Date.now() < session.cooldownUntil) note = 'Rate limited. Sending unlocks in about a minute.';
  else if (session.dead) note = 'Reset the sandbox to continue.';
  $('composerNote').textContent = note;
}

/* ---------- Rendering: chat ---------- */

function proposalCard(p, context) {
  const live = isActionable(p);
  const status = p.status === 'PENDING' && isExpired(p) ? 'EXPIRED' : p.status;
  const receipt = receiptFor(p);
  return h('div', { class: `voucher ${STATUS_TONE[status] ?? 'plain'}` },
    h('div', { class: 'voucher-head' },
      h('div', {}, h('strong', {}, `${p.order_id} refund`), h('small', {}, `${p.id}, ${human(p.reason)}`)),
      stamp(status)),
    pairs([
      ['Proposed', money(p.refund_paise)],
      status === 'SUCCEEDED' && ['Settled', money(receipt.settledPaise), 'good'],
      status === 'ESCALATED' && ['Settled', money(receipt.settledPaise), 'bad'],
    ]),
    status === 'ESCALATED' && h('p', { class: 'alert' },
      `Manual action needed: ${p.outcome_code}. Ticket ${receipt.escalationId ?? 'pending'}.`),
    status === 'EXECUTING' && session.stuck.has(p.id) && h('p', { class: 'alert' }, 'Still executing past the 60 second lease.'),
    h('button', {
      type: 'button',
      class: `btn ${live ? 'primary' : ''}`,
      'data-focus': `${context}-${p.id}`,
      onclick: () => openProposal(p.id),
    }, live ? 'Review and decide' : status === 'PENDING' ? 'View proposal' : 'View receipt'));
}

function decisionBlock(response) {
  const d = response.decision;
  if (!d) return null;
  return h('div', { class: 'decision' },
    h('p', {}, chip(d.decision, d.decision === 'ELIGIBLE' ? 'good' : d.decision === 'DENIED' ? 'bad' : 'warn'),
      ' ', h('b', {}, d.order_id), ' ', mono(d.outcome_code)),
    h('p', {}, d.summary),
    d.decision === 'ELIGIBLE' && !response.proposal
      && h('p', { class: 'muted' }, `Policy quote: ${money(d.refund_paise)}. No payment was staged from this answer.`),
    ruleList('Applied', d.applied_rules, 'good'),
    ruleList('Overridden', d.overridden_rules, 'struck'));
}

function reviewBlock(response) {
  const ticket = ticketFor(response);
  if (ticket) {
    return h('p', { class: 'notice good' }, 'Human review ticket ', mono(ticket.escalation_id),
      ticket.replayed ? ' already existed (replayed: true).' : ' is on the ledger.');
  }
  const offer = response.escalation_required === true && response.proposed_escalation_topic;
  if (!offer && response.answer_type !== 'REVIEW_REQUIRED') return null;
  return h('div', { class: 'notice warn' },
    h('p', {}, h('b', {}, 'Human review required')),
    offer && h('p', {}, response.proposed_escalation_topic),
    offer && h('button', {
      type: 'button',
      class: 'btn primary',
      disabled: session.busy.has(response.chat_trace_id) || session.dead,
      'data-focus': `review-${response.chat_trace_id}`,
      onclick: () => requestReview(response),
    }, session.busy.has(response.chat_trace_id) ? 'Creating ticket…' : 'Confirm human review'));
}

function assistantMessage(message) {
  const response = message.response;
  if (!response) return h('article', { class: 'msg agent' }, h('p', { class: 'body' }, richText(message.content)));
  const [label, tone] = ANSWER_LABELS[response.answer_type] ?? [response.answer_type, 'plain'];
  const proposal = response.proposal ? findProposal(response.proposal.id) : null;
  const key = response.chat_trace_id;
  const m = response.metrics;
  return h('article', { class: 'msg agent' },
    h('p', {}, chip(label, tone)),
    h('p', { class: 'body' }, richText(response.message)),
    response.grounding_blocked && h('p', { class: 'notice bad' }, 'The grounding guard blocked unsupported model output.'),
    response.warnings?.map((w) => h('p', { class: 'notice warn' }, w)),
    decisionBlock(response),
    ['ANSWER', 'CLARIFICATION', 'DENIED'].includes(response.answer_type)
      && h('p', { class: 'muted' }, 'This reply does not authorise any payment.'),
    proposal && proposalCard(proposal, `msg-${key}`),
    reviewBlock(response),
    response.citations?.length > 0 && disclosure(`cite-${key}`,
      `Policy sources (${response.citations.length}): ${response.citations.map((c) => c.section_id).join(', ')}`,
      response.citations.map((c) => h('blockquote', {},
        h('p', {}, h('b', {}, c.section_id), ` ${c.title}`),
        h('p', {}, c.excerpt),
        c.score !== null && c.score !== undefined && h('small', {}, `Retrieval score ${Number(c.score).toFixed(4)}`)))),
    h('footer', {},
      h('span', {}, `${duration(m.latency_ms)}, ${m.input_tokens} in / ${m.output_tokens} out, `
        + `₹${Number(m.estimated_cost_inr).toFixed(4)}, ${m.retrieval_mode}, ${m.tool_calls} tool calls`),
      h('button', {
        type: 'button',
        class: 'link',
        'data-focus': `trace-${key}`,
        onclick: () => openTrace(response, proposal),
      }, 'Open trace')));
}

function renderThread({ stick = false } = {}) {
  const thread = $('thread');
  const nearBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 80;
  const messages = session.data?.messages ?? [];
  const nodes = messages.map((m) => (m.role === 'user'
    ? h('article', { class: 'msg user' }, h('p', { class: 'body' }, m.content))
    : assistantMessage(m)));

  const turn = session.turn;
  const recorded = turn?.traceId && messages.some((m) => m.role === 'assistant' && m.trace_id === turn.traceId);
  if (turn && !recorded) {
    nodes.push(h('article', { class: 'msg user' }, h('p', { class: 'body' }, turn.payload.message)));
    if (turn.response) {
      nodes.push(assistantMessage({ content: turn.response.message, response: turn.response }));
    } else {
      nodes.push(h('article', { class: 'msg agent' },
        h('p', { class: turn.stalled ? 'muted' : 'muted working' }, turn.phase),
        turn.stalled && h('p', { class: 'actions' },
          h('button', { type: 'button', class: 'btn primary', onclick: () => { render(); runTurn(turn); } }, 'Retry same message'),
          h('button', { type: 'button', class: 'btn', onclick: () => { session.turn = null; refresh(); } }, 'Stop waiting'))));
    }
  }
  if (session.failed) {
    const f = session.failed;
    nodes.push(h('div', { class: 'notice bad' },
      h('p', {}, `Not sent: ${f.reason}`),
      !session.budgetOut && h('button', {
        type: 'button', class: 'btn', disabled: !canSend(),
        onclick: () => sendMessage(f.message, f.chaos_mode, f.preset_id),
      }, 'Send again')));
  }
  if (!nodes.length && session.data) {
    nodes.push(h('div', { class: 'welcome' },
      h('h2', {}, 'No refund moves without your click.'),
      h('p', {}, 'Pick a test ticket or type your own. Python decides eligibility and money; the model only reads policy and stages proposals.'),
      presets.map((p) => presetButton(p, true))));
  }
  thread.replaceChildren(...nodes);
  if (stick || nearBottom) thread.scrollTop = nodes.length && messages.length + (turn ? 1 : 0) ? thread.scrollHeight : 0;
}

function renderPendingBar() {
  const bar = $('pendingBar');
  const p = findProposal(session.data?.conversation_state.pending_proposal_id);
  bar.hidden = !isActionable(p);
  if (bar.hidden) return bar.replaceChildren();
  bar.replaceChildren(
    h('p', {}, h('b', {}, `${p.order_id} is waiting for you`), h('span', {}, `${money(p.refund_paise)} pending approval`)),
    h('button', { type: 'button', class: 'btn primary', 'data-focus': 'pending', onclick: () => openApproval(p.id) }, 'Review'));
}

/* ---------- Rendering: ledger ---------- */

function row(key, id, title, subtitle, amount, badges, ...detail) {
  return disclosure(key,
    h('span', { class: 'row' },
      h('code', {}, id),
      h('span', { class: 'who' }, h('b', {}, title), h('small', {}, subtitle)),
      h('span', { class: 'sum' }, h('b', {}, amount), h('span', {}, badges))),
    h('div', { class: 'row-detail' }, ...detail));
}

function orderRow(o) {
  const tone = o.status === 'REFUNDED' ? 'good' : o.status === 'CANCELLED' ? 'bad' : 'plain';
  return row(`order-${o.order_id}`, o.order_id, o.item_name, `${o.customer_name}, ${human(o.tier)}, ${o.region}`,
    money(o.total_paid_paise),
    [chip(human(o.status), tone), o.fraud_hold && chip('Fraud hold', 'bad'), o.chargeback_active && chip('Chargeback', 'bad'),
      o.chaos_scenario !== 'NONE' && chip('Chaos', 'warn')],
    pairs([
      ['Account', o.account_id], ['Category', human(o.category)], ['Item price', money(o.item_price_paise)],
      ['Shipping', money(o.shipping_paise)], ['Payment', human(o.payment_status)], ['Ordered', o.order_date],
      ['Delivered', o.delivered_date ?? 'Not delivered'], ['Promised', o.promised_delivery_date ?? 'None'],
      ['Shipment', human(o.shipment_status ?? 'none')], ['Carrier', o.carrier ?? 'None'],
      ['Opened', o.opened ? 'Yes' : 'No'], ['Defect verified', o.defect_verified ? 'Yes' : 'No'],
      ['Refunds in 90 days', o.refund_count_90d], ['Chaos scenario', human(o.chaos_scenario)],
    ], 'grid'),
    h('button', {
      type: 'button', class: 'btn', 'data-focus': `ask-${o.order_id}`,
      onclick: () => {
        $('messageInput').value = `Please check refund eligibility for ${o.order_id}.`;
        setView('chat');
        $('messageInput').focus();
      },
    }, 'Ask about this order'));
}

function refundRow(r) {
  return row(`refund-${r.refund_id}`, r.order_id, r.refund_id, `${human(r.reason)}, ${new Date(r.created_at).toLocaleString('en-IN')}`,
    money(r.amount_paise), [chip(human(r.status), r.status === 'COMPLETED' ? 'good' : 'warn')],
    pairs([
      ['Proposal', r.proposal_id ?? 'Seeded record'], ['Gateway transaction', mono(r.gateway_txn_id)],
      ['Idempotency key', mono(r.idempotency_key)], ['Restocking fee', money(r.restocking_fee_paise)],
      ['Shipping refunded', money(r.shipping_refund_paise)],
    ], 'grid'),
    ruleList('Applied', r.applied_rules, 'good'));
}

function escalationRow(e) {
  return row(`esc-${e.escalation_id}`, e.order_id ?? 'General', e.escalation_id, human(e.reason_code), '',
    [chip(e.proposal_id ? 'Manual action' : 'Review', e.proposal_id ? 'bad' : 'warn')],
    h('p', {}, e.summary),
    pairs([['Proposal', e.proposal_id ?? 'None'], ['Created', new Date(e.created_at).toLocaleString('en-IN')]], 'grid'));
}

function searchText(item) {
  const values = Object.values(item).flat();
  const flags = [
    item.fraud_hold && 'fraud hold',
    item.chargeback_active && 'chargeback',
    item.chaos_scenario && item.chaos_scenario !== 'NONE' && 'chaos',
  ];
  return [...values, ...values.map((v) => human(v)), ...flags.filter(Boolean)].join(' ').toLowerCase();
}

function renderLedger() {
  const data = session.data;
  for (const button of $('ledgerTabs').children) {
    button.setAttribute('aria-selected', String(button.dataset.tab === view.tab));
    button.querySelector('span').textContent = data ? data[button.dataset.tab].length : '';
  }
  const box = $('ledger');
  if (!data) return box.replaceChildren(h('p', { class: 'empty' }, 'Loading the ledger…'));
  const query = view.query.trim().toLowerCase();
  const items = data[view.tab].filter((item) => !query || searchText(item).includes(query));
  const builders = {
    orders: orderRow,
    refunds: refundRow,
    escalations: escalationRow,
    proposals: (p) => proposalCard(p, 'ledger'),
  };
  const empty = query ? 'Nothing matches that search.' : `No ${view.tab} yet. They appear here as you work tickets.`;
  box.replaceChildren(...(items.length ? items.map(builders[view.tab]) : [h('p', { class: 'empty' }, empty)]));
}

/* ---------- Rendering: approval and receipt dialog ---------- */

function moneyTable(p) {
  return h('table', { class: 'money' }, h('tbody', {}, [
    ['Merchandise (gross)', money(p.gross_paise)],
    ['Restocking fee', `− ${money(p.fee_paise)}`],
    ['Shipping refunded', `+ ${money(p.shipping_refund_paise)}`],
    ['Net refund', money(p.refund_paise)],
  ].map(([k, v]) => h('tr', {}, h('th', { scope: 'row' }, k), h('td', {}, v)))));
}

function outcomeSection(p) {
  const receipt = receiptFor(p);
  const response = session.receipts.get(p.id);
  if (p.status === 'SUCCEEDED') {
    return h('section', { class: 'outcome good' },
      h('h3', {}, 'Refund settled'),
      pairs([
        ['Settled amount', money(receipt.settledPaise)], ['Refund ID', mono(receipt.refundId)],
        ['Gateway transaction', mono(receipt.gatewayId)], ['Gateway attempts', p.attempts],
        ['Idempotency key', mono(p.idempotency_key)],
        response?.replayed && ['This response', chip('replayed: true', 'info')],
      ]));
  }
  if (p.status === 'ESCALATED') {
    return h('section', { class: 'outcome bad', role: 'alert' },
      h('h3', {}, 'Not refunded. Manual action required'),
      receipt.message && h('p', {}, receipt.message),
      pairs([
        ['Outcome', mono(p.outcome_code)], ['Shipment', mono(receipt.shipment)],
        ['Refund status', mono(receipt.refundStatus)], ['Refund ID', mono(receipt.refundId ?? 'null')],
        ['Settled amount', money(receipt.settledPaise)], ['Proposed, not settled', money(p.refund_paise)],
        ['Gateway attempts', p.attempts], ['Idempotency key', mono(p.idempotency_key)],
        ['Escalation ticket', mono(receipt.escalationId)],
      ]));
  }
  if (p.status === 'EXECUTING') {
    return h('section', { class: 'outcome info' },
      h('h3', {}, session.stuck.has(p.id) ? 'Still executing after 60 seconds' : 'Executing'),
      h('p', {}, `Phase: ${human(p.execution_phase)}. Attempts so far: ${p.attempts}.`),
      session.stuck.has(p.id) && h('button', {
        type: 'button', class: 'btn primary', disabled: session.busy.has(p.id),
        onclick: () => approve(p.id),
      }, 'Retry approval of this same proposal'));
  }
  const why = p.status === 'PENDING'
    ? (isExpired(p) ? 'This proposal has expired. Ask for a fresh one in chat.' : 'This proposal is not the current pending one.')
    : `This proposal is ${p.status.toLowerCase()}. Nothing was paid.`;
  return h('section', { class: 'outcome' }, h('p', {}, why), p.outcome_code && h('p', {}, mono(p.outcome_code)));
}

function replaySection(p) {
  if (!['SUCCEEDED', 'ESCALATED'].includes(p.status)) return null;
  const replay = session.replays.get(p.id);
  const refundRows = session.data.refunds.filter((r) => r.order_id === p.order_id).length;
  return h('section', { class: 'replay' },
    h('h3', {}, 'Idempotency check'),
    h('p', {}, 'Send the same approval again. It must return the recorded result without moving money twice.'),
    h('button', {
      type: 'button', class: 'btn', disabled: session.busy.has(p.id) || session.dead,
      'data-focus': 'replay', onclick: () => approve(p.id, { replay: true }),
    }, session.busy.has(p.id) ? 'Replaying…' : 'Replay approval'),
    replay && h('div', { class: 'notice good' }, pairs([
      ['replayed', mono(replay.replayed)], ['Replays sent', replay.count], ['Status', replay.status],
      ['Refund ID', mono(replay.refund_id ?? 'null')], [`Refund rows for ${p.order_id}`, refundRows],
    ])));
}

function renderDialog() {
  const dialog = $('approveDialog');
  if (!session.dialogId) return;
  const p = findProposal(session.dialogId);
  if (!p) return closeDialogs();
  const confirming = isActionable(p);
  const busy = session.busy.has(p.id);
  const scroll = dialog.querySelector('.sheet-body')?.scrollTop ?? 0;
  const note = session.notes.get(p.id);
  const shown = p.status === 'PENDING' && isExpired(p) ? 'EXPIRED' : p.status;
  const badge = stamp(shown);
  if (dialog.dataset.stamped !== `${p.id}:${shown}`) badge.classList.add('press');
  dialog.dataset.stamped = `${p.id}:${shown}`;
  const minutes = Math.max(0, Math.floor((Date.parse(p.expires_at) - Date.now()) / 60000));

  dialog.replaceChildren(
    h('header', { class: 'sheet-head' },
      h('div', {},
        h('h2', { id: 'approveTitle' }, confirming ? `Approve refund for ${p.order_id}?` : `${p.order_id} proposal`),
        h('p', {}, `${p.id}, ${human(p.reason)}`)),
      badge),
    h('div', { class: 'sheet-body' },
      !confirming && outcomeSection(p),
      note && h('p', { class: 'notice warn' }, note),
      h('p', {}, chip(p.chaos_mode ? 'Chaos mode on for this proposal' : 'Chaos mode off for this proposal', p.chaos_mode ? 'warn' : 'plain')),
      h('h3', {}, 'Actions, in order'),
      h('ol', { class: 'steps' }, p.actions.map((action) => h('li', { class: action === 'CANCEL_SHIPMENT' ? 'danger' : '' },
        h('b', {}, ACTION_TEXT[action] ?? human(action)), ' ', mono(action),
        action === 'CANCEL_SHIPMENT' && h('p', {}, 'Irreversible. The shipment is cancelled before payment is attempted, even if the refund then fails.')))),
      moneyTable(p),
      ruleList('Applied', p.applied_rules, 'good'),
      ruleList('Overridden', p.overridden_rules, 'struck'),
      pairs([['Idempotency key', mono(p.idempotency_key)]]),
      confirming && h('p', { class: 'muted' }, `Expires in about ${minutes} min. The global chaos switch does not change this proposal.`),
      replaySection(p)),
    h('footer', { class: 'sheet-foot' },
      h('button', { type: 'button', class: 'btn', 'data-focus': 'dialog-close', onclick: closeDialogs }, confirming ? 'Decide later' : 'Close'),
      h('button', {
        type: 'button', class: 'link', 'data-focus': 'dialog-trace',
        onclick: () => openTrace(null, p),
      }, 'Open trace'),
      confirming && h('button', {
        type: 'button', class: 'btn danger', disabled: busy, 'data-focus': 'reject', onclick: () => reject(p.id),
      }, 'Reject'),
      confirming && h('button', {
        type: 'button', class: 'btn primary', disabled: busy, 'data-focus': 'confirm', onclick: () => approve(p.id),
      }, busy ? 'Submitting…' : `Confirm ${money(p.refund_paise)}`)));
  dialog.querySelector('.sheet-body').scrollTop = scroll;
}

/* ---------- Trace drawer ---------- */

function openTrace(response, proposal) {
  const id = proposal?.id;
  const sources = [
    ['Chat turn', response?.chat_trace_id ?? proposal?.chat_trace_id],
    ['Approval', proposal?.approval_trace_id ?? session.receipts.get(id)?.approval_trace_id],
    ['Replay', session.replays.get(id)?.trace_id],
  ].filter(([, traceId]) => traceId);
  if (!sources.length) return;
  const dialog = $('traceDialog');
  if (!dialog.open) dialog.showModal();
  const preferred = !response && sources.find(([label]) => label === 'Approval');
  showTrace(sources, (preferred || sources[0])[1]);
}

async function showTrace(sources, traceId) {
  const current = session;
  const seq = ++current.traceSeq;
  $('traceTabs').replaceChildren(...sources.map(([label, id]) => h('button', {
    type: 'button', role: 'tab', 'aria-selected': String(id === traceId),
    onclick: () => showTrace(sources, id),
  }, label)));
  const body = $('traceBody');
  body.replaceChildren(h('p', { class: 'empty' }, 'Loading events…'));
  try {
    const { data } = await api('GET', `/api/traces/${encodeURIComponent(traceId)}`);
    if (current !== session || seq !== current.traceSeq) return;
    body.replaceChildren(
      h('p', { class: 'muted' }, `${data.events.length} events, trace `, mono(data.trace_id)),
      data.events.length
        ? h('ol', { class: 'events' }, data.events.map(traceEvent))
        : h('p', { class: 'empty' }, 'No events recorded for this trace.'));
  } catch (error) {
    if (error instanceof Stale || seq !== current.traceSeq) return;
    if (error.status === 404 || error.status === 410 || error.code === 'SESSION_REQUIRED') await handleError(error);
    else body.replaceChildren(h('p', { class: 'notice bad' }, error.message));
  }
}

function retrievalDetails(details) {
  return [
    pairs([
      ['Requested mode', details.requested_mode], ['Effective mode', details.effective_mode],
      details.fallback_used && ['Fallback reason', details.fallback_reason ?? 'Not given', 'bad'],
    ]),
    h('ul', { class: 'hits' }, (details.hits ?? []).map((hit) => h('li', {},
      h('p', {}, h('b', {}, hit.section_id), h('span', {},
        `score ${Number(hit.score).toFixed(4)}, BM25 ${Number(hit.bm25_score).toFixed(3)}, cosine ${hit.cosine_score === null ? 'n/a' : Number(hit.cosine_score).toFixed(3)}`)),
      h('p', {}, hit.excerpt)))),
  ];
}

function prettyJson(value) {
  return JSON.stringify(value, (key, v) => {
    if (typeof v !== 'string' || !/^\s*[[{]/.test(v)) return v;
    try { return JSON.parse(v); } catch { return v; }
  }, 2);
}

function traceEvent(e) {
  const bad = /FAIL|BLOCK|ESCALAT|CONFLICT/.test(e.status);
  const tone = bad ? 'bad' : /RETRY|RECOVER/.test(e.status) ? 'warn' : /SUCCESS|PASSED/.test(e.status) ? 'good' : 'plain';
  const details = e.details ?? {};
  return h('li', { class: tone },
    h('p', { class: 'event-head' }, h('b', {}, human(e.event_type)), chip(e.status, tone)),
    h('p', { class: 'muted' }, `#${e.sequence}, ${e.component}`
      + `${e.attempt ? `, attempt ${e.attempt}` : ''}, at +${duration(e.elapsed_ms)}, took ${duration(e.duration_ms)}, ${clock(e.created_at)}`),
    details.backoff_ms ? h('p', {}, `Backing off ${details.backoff_ms} ms before the next attempt.`) : null,
    details.error ? h('p', {}, details.error) : null,
    e.event_type === 'KB_RETRIEVAL' && retrievalDetails(details),
    Object.keys(details).length ? h('details', {}, h('summary', {}, 'Raw details'), h('pre', {}, prettyJson(details))) : null);
}

/* ---------- Wiring ---------- */

function render(options) {
  const focused = document.activeElement?.dataset?.focus;
  renderHeader();
  renderComposer();
  renderThread(options);
  renderPendingBar();
  renderLedger();
  renderDialog();
  if (focused && document.activeElement?.dataset?.focus !== focused) {
    const scope = $('approveDialog').open ? $('approveDialog') : document;
    scope.querySelector(`[data-focus="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }
}

function setView(name) {
  $('workspace').dataset.view = name;
  for (const b of $('viewSwitch').children) b.setAttribute('aria-pressed', String(b.dataset.view === name));
}

$('composer').addEventListener('submit', (event) => {
  event.preventDefault();
  const message = $('messageInput').value.trim();
  if (message) sendMessage(message, view.chaos);
});
$('messageInput').addEventListener('keydown', (event) => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $('composer').requestSubmit();
  }
});
$('chaosToggle').addEventListener('change', (event) => {
  view.chaos = event.target.checked;
  renderComposer();
});
$('resetBtn').addEventListener('click', resetSandbox);
$('search').addEventListener('input', (event) => {
  view.query = event.target.value;
  renderLedger();
});
$('ledgerTabs').addEventListener('click', (event) => {
  const tab = event.target.closest('[data-tab]')?.dataset.tab;
  if (!tab) return;
  view.tab = tab;
  $('ledger').scrollTop = 0;
  renderLedger();
});
$('viewSwitch').addEventListener('click', (event) => {
  const name = event.target.closest('[data-view]')?.dataset.view;
  if (name) setView(name);
});
$('traceClose').addEventListener('click', () => $('traceDialog').close());
$('approveDialog').addEventListener('close', () => {
  if ($('approveDialog').open) return;
  session.dialogId = null;
  delete $('approveDialog').dataset.stamped;
});
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && session.data && !session.dead && !resetting) refresh();
});
setInterval(() => {
  const pending = findProposal(session.data?.conversation_state.pending_proposal_id);
  if (pending && isExpired(pending) && !$('pendingBar').hidden) render();
}, 5000);

render();
boot();
