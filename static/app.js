const $ = (id) => document.getElementById(id);

const CHAT_BACKOFF_MS = [1000, 2000, 3000, 5000, 8000, 13000, 21000, 30000, 30000, 30000];
const POLL_BACKOFF_MS = [500, 1000, 2000, 3000, 5000, 8000, 10000, 10000, 10000, 10000, 10000];
const LEASE_MS = 60000;

const ANSWER_LABELS = {
  ANSWER: ['Answer', 'plain'],
  CLARIFICATION: ['Needs Detail', 'info'],
  APPROVAL_REQUIRED: ['Approval Required', 'warn'],
  REVIEW_REQUIRED: ['Human Review', 'warn'],
  DENIED: ['Denied by Policy', 'bad'],
  ABSTAIN: ['Out of Scope', 'violet'],
  PROCESSING: ['Processing', 'info'],
  SUCCESS: ['Completed', 'good'],
  ESCALATED: ['Escalated', 'bad'],
  ERROR: ['Error', 'bad'],
};

const STATUS_TONE = {
  PENDING: 'warn', EXECUTING: 'info', SUCCEEDED: 'good', REJECTED: 'plain',
  SUPERSEDED: 'plain', EXPIRED: 'plain', ESCALATED: 'bad', FAILED: 'bad',
};

const ACTION_TEXT = {
  CANCEL_SHIPMENT: 'Cancel Shipment',
  REFUND_PAYMENT: 'Refund Payment',
  ISSUE_REFUND: 'Refund Payment',
  REFUND: 'Refund Payment',
  ESCALATE_IF_FAILED: 'Auto-Escalate if Payment Fails',
};

const ORDER_FILTERS = {
  All: () => true,
  Chaos: (o) => o.chaos_scenario && o.chaos_scenario !== 'NONE',
  'High-Value / Fraud': (o) => o.fraud_hold || o.total_paid_paise >= 4000000,
  'EU / Holiday': (o) => o.region === 'EU' || String(o.order_date || '').includes('-12-'),
  Injection: (o) => String(o.order_id || '').startsWith('ORD-91'),
};

const view = { tab: 'orders', query: '', filter: 'All', chaos: false, open: new Set() };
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
    sagas: new Map(),
    sagaShown: new Set(),
    dialogId: null,
    traceSeq: 0,
  };
}

function nextGeneration() {
  session.abort.abort();
  session = freshSession(session.generation + 1);
  closeDialogs();
}

/* ---------- DOM & Formatting (XSS-Safe: textContent only) ---------- */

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

const money = (paise) => (Number(paise || 0) / 100).toLocaleString('en-IN', {
  style: 'currency', currency: 'INR', minimumFractionDigits: 2,
});
const human = (code) => String(code ?? '').replaceAll('_', ' ').toLowerCase().replace(/^\w/, (c) => c.toUpperCase());
const duration = (ms) => (ms >= 1000 ? `${(ms / 1000).toFixed(2)}s` : `${Math.round(ms)}ms`);
const clock = (iso) => new Date(iso).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const chip = (text, tone = 'plain') => h('span', { class: `chip ${tone}` }, text);
const mono = (text) => h('code', {}, String(text ?? 'none'));

function richText(text) {
  return String(text).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`)/).map((part) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return h('strong', {}, richText(part.slice(2, -2)));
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
  return h('div', { class: 'rules' }, h('span', {}, label), rules.map((r) => chip(r, tone)));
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
  setTimeout(() => node.remove(), tone === 'bad' ? 7500 : 4500);
}

/* ---------- Signature visuals: saga pipeline, rule ladder, money waterfall, blast radius ---------- */

const GATEWAY_EVENTS = new Set(['GATEWAY_ATTEMPT', 'GATEWAY_RETRY', 'GATEWAY_EXHAUSTED', 'GATEWAY_RECONCILED']);
const EXECUTED_STATES = ['EXECUTING', 'SUCCEEDED', 'ESCALATED', 'FAILED'];

/* Turns the approval trace into pipeline nodes. Pure display: every value comes from the API events. */
function sagaNodes(events, actions) {
  const wantsCancel = actions.includes('CANCEL_SHIPMENT');
  if (!events?.length) {
    return [
      { label: 'Claim', sub: 'Lock proposal', tone: 'plan' },
      wantsCancel && { label: 'Cancel shipment', sub: 'Irreversible', tone: 'plan' },
      { label: 'Payment gateway', sub: 'Bounded retries', tone: 'plan' },
      { label: 'Settle', sub: 'Refund or escalate', tone: 'plan' },
    ].filter(Boolean);
  }
  const first = (type) => events.find((e) => e.event_type === type);
  const nodes = [];
  const claim = first('HUMAN_APPROVAL_CLAIMED');
  nodes.push({ label: 'Claim', sub: claim ? `+${duration(claim.elapsed_ms)}` : 'Waiting', tone: claim ? 'good' : 'plan' });
  const ship = first('SHIPMENT_CANCELLED');
  if (wantsCancel || ship) {
    nodes.push({
      label: 'Cancel shipment',
      sub: ship ? `+${duration(ship.elapsed_ms)}` : 'Pending',
      note: ship ? 'Irreversible' : null,
      tone: ship ? 'good' : 'plan',
    });
  }
  for (const e of events.filter((x) => GATEWAY_EVENTS.has(x.event_type))) {
    const d = e.details ?? {};
    if (e.event_type === 'GATEWAY_ATTEMPT') {
      nodes.push({ label: `Try ${e.attempt}`, sub: `HTTP ${d.http_status ?? 200}`, note: d.gateway_txn_id ?? null, tone: 'good' });
    } else if (e.event_type === 'GATEWAY_RECONCILED') {
      nodes.push({ label: 'Reconciled', sub: 'Found committed txn', note: d.gateway_txn_id ?? null, tone: 'good' });
    } else {
      const exhausted = e.event_type === 'GATEWAY_EXHAUSTED';
      nodes.push({
        label: `Try ${e.attempt}`,
        sub: `HTTP ${d.http_status ?? '?'}`,
        note: exhausted ? 'Gave up' : (d.backoff_ms ? `Backoff ${d.backoff_ms} ms` : 'Retrying'),
        tone: exhausted ? 'bad' : 'warn',
      });
    }
  }
  const refund = first('REFUND_RECORDED');
  const escalated = first('EXECUTION_ESCALATED');
  if (refund) nodes.push({ label: 'Refund recorded', sub: money(refund.details?.amount_paise), tone: 'good', final: true });
  else if (escalated) nodes.push({ label: 'Escalated', sub: 'Manual action', tone: 'bad', final: true });
  else nodes.push({ label: 'Settling', sub: 'In progress', tone: 'plan' });
  return nodes;
}

function sagaView(nodes, key, compact = false) {
  const current = session;
  // Only a real execution animates. The planned preview must always be fully visible.
  const live = nodes.some((n) => n.tone !== 'plan');
  const animate = live && !current.sagaShown.has(key);
  if (animate) setTimeout(() => current.sagaShown.add(key), 900);
  return h('ol', { class: `saga${compact ? ' compact' : ''}${animate ? ' reveal' : ''}`, 'aria-label': 'Execution pipeline' },
    nodes.map((n, i) => h('li', { class: `node ${n.tone}${n.final ? ' final' : ''}`, style: `--i:${i}` },
      h('span', { class: 'node-dot', 'aria-hidden': 'true' }),
      h('span', { class: 'node-body' },
        h('b', {}, n.label),
        h('small', {}, n.sub),
        n.note && h('small', { class: 'node-note' }, n.note)))));
}

function sagaBlock(p, ctx) {
  const events = session.sagas.get(p.id)?.events ?? null;
  const executed = EXECUTED_STATES.includes(p.status);
  return sagaView(sagaNodes(executed ? events : null, p.actions), `${ctx}:${p.id}:${events?.length ?? 0}`);
}

function sagaForCard(p) {
  if (!EXECUTED_STATES.includes(p.status)) return null;
  const events = session.sagas.get(p.id)?.events;
  if (!events?.length) return null;
  return sagaView(sagaNodes(events, p.actions), `card:${p.id}:${events.length}`, true);
}

function sagaFromEvents(events, traceId) {
  if (!events.some((e) => e.event_type === 'HUMAN_APPROVAL_CLAIMED')) return null;
  return sagaView(sagaNodes(events, []), `drawer:${traceId}:${events.length}`);
}

/* Loads the approval trace for any executed proposal so the pipeline survives reloads. */
function syncSagas() {
  const current = session;
  for (const p of current.data?.proposals ?? []) {
    const traceId = p.approval_trace_id ?? current.receipts.get(p.id)?.approval_trace_id;
    if (!traceId || !EXECUTED_STATES.includes(p.status)) continue;
    const stamp = `${traceId}:${p.status}:${p.attempts}:${p.execution_phase}`;
    const known = current.sagas.get(p.id);
    if (known && known.stamp === stamp) continue;
    current.sagas.set(p.id, { ...known, stamp });
    api('GET', `/api/traces/${encodeURIComponent(traceId)}`).then(({ data }) => {
      if (current !== session) return;
      current.sagas.set(p.id, { events: data.events, stamp });
      render();
    }).catch(() => {
      if (current === session) current.sagas.set(p.id, { ...current.sagas.get(p.id), stamp: `${stamp}:retry` });
    });
  }
}

/* Money waterfall. Bar geometry is display only; amounts are the backend's integer paise. */
function waterfall({ gross, fee, ship, net, feeLabel }) {
  const g = Number(gross || 0);
  const f = Number(fee || 0);
  const s = Number(ship || 0);
  const n = Number(net || 0);
  const scale = Math.max(g, n, g - f + s, 1);
  const pct = (v) => `${Math.max(0, Math.min(100, (v / scale) * 100)).toFixed(2)}%`;
  const row = (cls, label, value, left, width) => h('div', { class: `wf-row ${cls}` },
    h('span', { class: 'wf-label' }, label),
    h('span', { class: 'wf-track' }, h('i', { class: 'wf-bar', style: `left:${pct(left)};width:${pct(width)}` })),
    h('span', { class: 'wf-val' }, value));
  return h('div', { class: 'wf' },
    row('gross', 'Merchandise', money(g), 0, g),
    row('fee', feeLabel ?? 'Restocking fee', `\u2212 ${money(f)}`, g - f, f),
    row('ship', 'Shipping refunded', `+ ${money(s)}`, g - f, s),
    row('net', 'Net refund', money(n), 0, n));
}

/* Rule precedence: compact 2-row pill flow so the Money Waterfall stays the hero. */
function ruleLadder(applied = [], overridden = []) {
  const cleanOver = overridden.filter((r) => !applied.includes(r));
  if (!applied.length && !cleanOver.length) return null;
  return h('div', { class: 'ladder' },
    h('span', { class: 'ladder-title' }, 'Rule precedence'),
    cleanOver.length > 0 && h('div', { class: 'ladder-row' },
      h('span', { class: 'ladder-lbl' }, 'Overridden'),
      h('div', { class: 'ladder-pills' },
        cleanOver.map((r) => h('span', { class: 'rung-pill out' }, h('span', { class: 'rung-x' }, '\u00d7'), h('code', {}, r))))),
    applied.length > 0 && h('div', { class: 'ladder-row' },
      h('span', { class: 'ladder-lbl win' }, cleanOver.length ? '\u21b3 Applied' : 'Applied'),
      h('div', { class: 'ladder-pills' },
        applied.map((r) => h('span', { class: 'rung-pill win' }, h('span', { class: 'rung-ok' }, '\u2713'), h('code', {}, r))))));
}

/* Before/after of everything an approval can touch, taken from the live ledger state. */
function blastRadius(p) {
  const order = findOrder(p.order_id);
  const refundRows = session.data.refunds.filter((r) => r.order_id === p.order_id).length;
  const cancels = p.actions.includes('CANCEL_SHIPMENT');
  const pays = p.actions.includes('ISSUE_REFUND');
  const rows = [];
  if (cancels) rows.push(['Shipment', human(order?.shipment_status ?? 'unknown'), 'Cancelled', 'Irreversible', 'bad']);
  if (pays) {
    rows.push(['Customer payment', money(0), money(p.refund_paise), 'Via gateway', 'plain']);
    rows.push(['Refund ledger rows', String(refundRows), String(refundRows + 1), 'On success', 'plain']);
    if (order) {
      rows.push(['Refunds in 90 days', String(order.refund_count_90d), String(order.refund_count_90d + 1), 'On success', 'plain']);
      rows.push(['Order status', human(order.status), 'Refunded', 'On success', 'plain']);
    }
  }
  return h('section', { class: 'blast' },
    h('h3', {}, 'Blast radius: what changes'),
    rows.map(([key, from, to, tag, tone]) => h('div', { class: 'blast-row' },
      h('span', { class: 'blast-key' }, key),
      h('span', { class: 'blast-change' }, h('span', { class: 'blast-from' }, from), h('span', { class: 'blast-arrow' }, '\u2192'), h('span', { class: 'blast-to' }, to)),
      chip(tag, tone === 'bad' ? 'bad' : 'plain'))),
    p.actions.includes('ESCALATE_IF_FAILED') && h('p', { class: 'blast-fail' }, cancels
      ? 'If payment cannot be confirmed: the shipment stays cancelled, the refund is marked unconfirmed and an escalation ticket opens.'
      : 'If payment cannot be confirmed: no money is recorded as moved and an escalation ticket opens.'));
}

/* ---------- HTTP Client ---------- */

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
    throw new ApiError(0, 'NETWORK', 'Connection dropped before the server responded.');
  }
  if (generation !== session.generation) throw new Stale();
  if (!response.ok) {
    const detail = data?.detail;
    const message = Array.isArray(detail)
      ? detail.map((d) => d.msg).join('. ')
      : detail?.message ?? `Server returned HTTP ${response.status}.`;
    throw new ApiError(response.status, Array.isArray(detail) ? 'VALIDATION' : detail?.code ?? null, message);
  }
  if (data === null) throw new ApiError(0, 'NETWORK', 'Server response was incomplete.');
  return { status: response.status, data };
}

async function handleError(error) {
  if (error instanceof Stale) return;
  if (!(error instanceof ApiError)) {
    console.error(error);
    toast('Unexpected UI error. Reload to continue.', 'bad');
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

/* ---------- Session & Refresh ---------- */

async function boot() {
  try {
    const { data } = await api('POST', '/api/session');
    session.id = data.session_id;
    session.info = data;
    await load();
  } catch (error) {
    if (error instanceof Stale) return;
    showBanner(`Could not initialize sandbox: ${error.message}`, 'Retry', () => { hideBanner(); boot(); });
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
  syncSagas();
}

async function refresh() {
  const current = session;
  const seq = ++current.refreshSeq;
  const [state, metrics] = await Promise.allSettled([api('GET', '/api/state'), api('GET', '/api/metrics')]);
  if (current !== session) return false;
  if (state.status === 'fulfilled') {
    const data = state.value.data;
    if (data.session_id !== current.id) {
      toast('Sandbox was reset in another tab. Syncing fresh state.', 'warn');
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
  if (failure && !(failure instanceof Stale)) toast(`Refresh failed: ${failure.message}`, 'bad');
  render();
  resumePolls();
  syncSagas();
  return state.status === 'fulfilled';
}

async function resetSandbox() {
  if (resetting) return;
  resetting = true;
  nextGeneration();
  hideBanner();
  $('messageInput').value = '';
  $('messageInput').style.height = '';
  view.open.clear();
  view.chaos = false;
  render();
  try {
    const { data } = await api('POST', '/api/reset');
    session.id = data.session_id;
    await load();
    toast('Fresh 30-order sandbox initialized.', 'good');
  } catch (error) {
    if (!(error instanceof Stale)) {
      toast(`Reset failed: ${error.message}`, 'bad');
      await load().catch(() => boot());
    }
  } finally {
    resetting = false;
    render();
  }
}

/* ---------- Chat Flow ---------- */

function canSend() {
  return Boolean(session.data) && !session.dead && !session.budgetOut && !resetting
    && Date.now() >= session.cooldownUntil && (!session.turn || session.turn.done);
}

function sendMessage(message, chaosMode, presetId) {
  if (!canSend()) return;
  const payload = { message, chaos_mode: chaosMode, client_message_id: crypto.randomUUID() };
  if (presetId) payload.preset_id = presetId;
  session.failed = null;
  session.turn = { payload, phase: 'Retrieving policies & evaluating order state…', done: false, stalled: false, traceId: null, response: null };
  if ($('messageInput').value.trim() === message) {
    $('messageInput').value = '';
    $('messageInput').style.height = '';
  }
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
      turn.phase = 'Processing on server…';
    } catch (error) {
      if (error instanceof Stale) return;
      const retryable = error.status === 0 || error.code === 'TURN_IN_PROGRESS' || (error.status >= 500 && !error.code);
      if (!retryable) return failTurn(turn, error);
      turn.phase = 'Connection interrupted — retrying safely with same message ID…';
    }
    if (current !== session || session.turn !== turn) return;
    if (attempt >= CHAT_BACKOFF_MS.length) break;
    render();
    await sleep(CHAT_BACKOFF_MS[attempt]);
    if (current !== session || session.turn !== turn) return;
  }
  turn.stalled = true;
  turn.phase = 'Still waiting on server response.';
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

/* ---------- Proposals & Approval Execution ---------- */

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
        toast('Proposal is no longer pending — nothing executed.', 'warn');
        return;
      }
    }
    const { data } = await api('POST', `/api/proposals/${encodeURIComponent(id)}/approve`);
    current.stuck.delete(id);
    if (replay) {
      const count = (current.replays.get(id)?.count ?? 0) + 1;
      current.replays.set(id, { ...data, count });
      toast(`Idempotent replay confirmed (replayed: ${data.replayed})`, 'good');
    } else {
      if (data.status !== 'EXECUTING') current.receipts.set(id, data);
      if (data.status === 'SUCCEEDED') toast(`Refund ${data.refund_id} settled cleanly.`, 'good');
      if (data.status === 'ESCALATED') toast(`Partial failure escalated (${data.escalation_id}).`, 'bad');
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
      session.notes.set(id, 'Outcome uncertain — observing original proposal without re-sending.');
      pollProposal(id);
    } else if (data.status === 'PENDING') {
      session.notes.set(id, 'Request did not reach server. Proposal remains pending.');
    } else {
      await refresh();
    }
  } catch (error) {
    if (error instanceof Stale) return;
    session.notes.set(id, 'Outcome uncertain. Refresh ledger before retrying.');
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
    toast('Proposal rejected — zero funds moved.');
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

/* ---------- Standalone Escalations ---------- */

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
    toast(data.replayed ? `Ticket ${data.escalation_id} already existed (replayed: true)` : `Escalation ${data.escalation_id} created.`, 'good');
    await refresh();
  } catch (error) {
    await handleError(error);
  } finally {
    current.busy.delete(key);
    if (current === session) render();
  }
}

/* ---------- Rendering: Topbar & Composer ---------- */

function showBanner(message, action, onClick) {
  const banner = $('banner');
  banner.replaceChildren(h('p', {}, message), h('button', { type: 'button', class: 'btn', onclick: onClick }, action));
  banner.hidden = false;
}
function hideBanner() { $('banner').hidden = true; }

function renderHeader() {
  const info = session.info;
  const modelShort = info?.model ? info.model.split('/').pop() : 'loading…';
  $('facts').replaceChildren(...[
    ['Clock', info?.app_today ?? '…'],
    ['Model', modelShort],
    ['RAG', info?.retrieval_mode ? (info.retrieval_mode === 'hybrid' ? 'Hybrid RRF' : info.retrieval_mode.toUpperCase()) : '…'],
  ].map(([k, v]) => h('div', { class: 'env-pill' }, h('dt', {}, k), h('dd', { title: info?.model || v }, v))));

  $('chaosToggle').checked = view.chaos;
  $('resetBtn').disabled = resetting;
  $('resetLabel').textContent = resetting ? 'Resetting…' : 'Reset';

  const m = session.metrics;
  $('metricsLabel').textContent = m?.tickets
    ? `${m.tickets} turns · p50 ${duration(m.p50_latency_ms)} · ₹${m.total_cost_inr.toFixed(2)}`
    : 'Telemetry (0 turns)';
  $('metrics').replaceChildren(...(m ? [
    ['Completed Turns', m.tickets],
    ['p50 Latency', duration(m.p50_latency_ms)],
    ['p95 Latency', duration(m.p95_latency_ms)],
    ['Avg Tokens (In/Out)', `${Math.round(m.avg_input_tokens)} / ${Math.round(m.avg_output_tokens)}`],
    ['Avg Cost (USD)', `$${m.avg_cost_usd.toFixed(5)}`],
    ['Total Spend (INR)', `₹${m.total_cost_inr.toFixed(4)}`],
  ].map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, String(v)))) : []));

  if (session.dead) showBanner('Sandbox session expired. Start a fresh sandbox to continue.', 'Reset Sandbox', resetSandbox);
}

function usePreset(preset) {
  if (!canSend()) return;
  view.chaos = preset.chaos_mode;
  setView('chat');
  sendMessage(preset.prompt, preset.chaos_mode, preset.id);
}

function presetPill(preset) {
  return h('button', {
    type: 'button',
    class: 'preset-pill',
    title: preset.description,
    disabled: !canSend(),
    'data-focus': `preset-${preset.id}`,
    onclick: () => usePreset(preset),
  }, h('span', { class: `cat-dot ${preset.category}` }), preset.label);
}

function bentoCard(preset) {
  return h('button', {
    type: 'button',
    class: 'bento-card',
    disabled: !canSend(),
    'data-focus': `preset-full-${preset.id}`,
    onclick: () => usePreset(preset),
  },
  h('div', { class: 'bento-top' },
    h('span', { class: 'bento-title' }, h('span', { class: `cat-dot ${preset.category}` }), preset.label),
    preset.chaos_mode && h('span', { class: 'bento-tag' }, 'Chaos ON')),
  h('span', { class: 'bento-desc' }, preset.description));
}

function renderComposer() {
  $('presets').replaceChildren(...presets.map(presetPill));
  $('sendBtn').disabled = !canSend();
  let note = view.chaos ? 'Chaos Mode armed — next turn simulates gateway faults.' : '';
  if (session.budgetOut) note = 'Daily demo budget reached. Your draft text is preserved.';
  else if (Date.now() < session.cooldownUntil) note = 'Rate limited — unlocks in ~60s.';
  else if (session.dead) note = 'Reset the sandbox to continue.';
  $('composerNote').textContent = note;
}

/* ---------- Rendering: Chat & Action Cards ---------- */

function proposalCard(p, context) {
  const live = isActionable(p);
  const status = p.status === 'PENDING' && isExpired(p) ? 'EXPIRED' : p.status;
  const tone = STATUS_TONE[status] ?? 'plain';
  const receipt = receiptFor(p);
  return h('div', { class: `action-card ${tone}` },
    h('div', { class: 'action-card-head' },
      h('div', {}, h('strong', {}, `${p.order_id} · ${human(p.reason)}`), h('small', {}, p.id)),
      chip(human(status), tone)),
    pairs([
      ['Proposed Refund', money(p.refund_paise)],
      status === 'SUCCEEDED' && ['Settled Amount', money(receipt.settledPaise), 'good'],
      status === 'ESCALATED' && ['Settled Amount', money(receipt.settledPaise), 'bad'],
      status === 'ESCALATED' && ['Escalation Ticket', mono(receipt.escalationId ?? 'pending'), 'bad'],
    ]),
    status === 'ESCALATED' && h('p', { class: 'alert-line' },
      `Partial failure (${p.outcome_code}): manual finance reconciliation required.`),
    status === 'EXECUTING' && session.stuck.has(p.id) && h('p', { class: 'alert-line' }, 'Execution exceeded 60s lease — inspect or retry.'),
    sagaForCard(p),
    h('div', { class: 'action-card-foot' },
      h('button', {
        type: 'button',
        class: `btn ${live ? 'primary' : ''}`,
        'data-focus': `${context}-${p.id}`,
        onclick: () => openProposal(p.id),
      }, live ? 'Review & Approve' : status === 'PENDING' ? 'Inspect Proposal' : 'View Receipt'),
      (p.chat_trace_id || p.approval_trace_id) && h('button', {
        type: 'button',
        class: 'btn ghost',
        onclick: () => openTrace(null, p),
      }, 'Trace')));
}

function decisionBlock(response) {
  const d = response.decision;
  if (!d) return null;
  const dTone = d.decision === 'ELIGIBLE' ? 'good' : d.decision === 'DENIED' ? 'bad' : 'warn';
  const showWaterfall = d.decision === 'ELIGIBLE';
  return h('div', { class: 'decision' },
    h('div', { class: 'decision-top' },
      chip(d.decision, dTone),
      h('strong', {}, d.order_id),
      mono(d.outcome_code),
      d.addendum_applied && chip('Dec Addendum', 'violet'),
      showWaterfall && !response.proposal && chip('Quote only', 'plain')),
    !showWaterfall && h('p', { class: 'decision-summary' }, d.summary),
    showWaterfall && waterfall({
      gross: d.merchandise_paise, fee: d.fee_paise, ship: d.shipping_refund_paise, net: d.refund_paise,
      feeLabel: `Restocking fee (${d.fee_bps / 100}%)`,
    }),
    ruleLadder(d.applied_rules, d.overridden_rules));
}

function reviewBlock(response) {
  const ticket = ticketFor(response);
  if (ticket) {
    return h('p', { class: 'notice good' }, 'Human review ticket ', mono(ticket.escalation_id),
      ticket.replayed ? ' already existed (replayed: true).' : ' created on ledger.');
  }
  const offer = response.escalation_required === true && response.proposed_escalation_topic;
  if (!offer && response.answer_type !== 'REVIEW_REQUIRED') return null;
  return h('div', { class: 'notice warn' },
    h('strong', {}, 'Human review required'),
    offer && h('p', {}, response.proposed_escalation_topic),
    offer && h('button', {
      type: 'button',
      class: 'btn primary',
      disabled: session.busy.has(response.chat_trace_id) || session.dead,
      'data-focus': `review-${response.chat_trace_id}`,
      onclick: () => requestReview(response),
    }, session.busy.has(response.chat_trace_id) ? 'Creating ticket…' : 'Confirm & Escalate'));
}

function assistantMessage(message) {
  const response = message.response;
  if (!response) return h('article', { class: 'msg agent' }, h('p', { class: 'body' }, richText(message.content)));
  const [label, tone] = ANSWER_LABELS[response.answer_type] ?? [response.answer_type, 'plain'];
  const proposal = response.proposal ? findProposal(response.proposal.id) : null;
  const key = response.chat_trace_id;
  const m = response.metrics;
  const hideDuplicateProse = Boolean(
    response.decision && response.decision.decision === 'ELIGIBLE'
    && /^\*\*Decision:\s*ELIGIBLE\*\*/.test(String(response.message || '').trim())
  );
  const compactLead = hideDuplicateProse
    ? (response.proposal
      ? `Order ${response.decision.order_id} is eligible. Review the breakdown below and click Confirm to execute.`
      : `Order ${response.decision.order_id} is eligible (day ${response.decision.days_since_delivery ?? '?'} of ${response.decision.window_days ?? '?'}-day window). No money has moved yet — reply "yes please" or ask to stage when ready.`)
    : response.message;
  return h('article', { class: 'msg agent' },
    h('div', { class: 'actions' }, chip(label, tone), response.grounding_blocked && chip('Grounding Guard Triggered', 'bad')),
    h('p', { class: 'body' }, richText(compactLead)),
    response.warnings?.map((w) => h('p', { class: 'notice warn' }, w)),
    decisionBlock(response),
    proposal && proposalCard(proposal, `msg-${key}`),
    reviewBlock(response),
    response.citations?.length > 0 && disclosure(`cite-${key}`,
      `Policy Citations (${response.citations.length}): ${response.citations.map((c) => c.section_id).join(' · ')}`,
      response.citations.map((c) => h('blockquote', {},
        h('div', {}, h('strong', {}, c.section_id), ` — ${c.title}`),
        h('p', {}, c.excerpt),
        c.score !== null && c.score !== undefined && h('small', {}, `Score ${Number(c.score).toFixed(4)}`)))),
    h('footer', {},
      h('span', {}, `${duration(m.latency_ms)} · ${m.input_tokens + m.output_tokens} tok · ₹${Number(m.estimated_cost_inr).toFixed(3)} · ${m.retrieval_mode} · ${m.tool_calls} tools`),
      h('button', {
        type: 'button',
        class: 'link',
        'data-focus': `trace-${key}`,
        onclick: () => openTrace(response, proposal),
      }, 'Execution Trace →')));
}

function renderThread({ stick = false } = {}) {
  const thread = $('thread');
  const nearBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 90;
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
        h('div', { class: 'working-pill' }, !turn.stalled && h('span', { class: 'pulse-ring' }), turn.phase),
        turn.stalled && h('div', { class: 'actions' },
          h('button', { type: 'button', class: 'btn primary', onclick: () => { render(); runTurn(turn); } }, 'Retry Same Message'),
          h('button', { type: 'button', class: 'btn ghost', onclick: () => { session.turn = null; refresh(); } }, 'Cancel Wait'))));
    }
  }
  if (session.failed) {
    const f = session.failed;
    nodes.push(h('div', { class: 'notice bad' },
      h('p', {}, `Failed to send: ${f.reason}`),
      !session.budgetOut && h('button', {
        type: 'button', class: 'btn', disabled: !canSend(),
        onclick: () => sendMessage(f.message, f.chaos_mode, f.preset_id),
      }, 'Try Again')));
  }
  if (!nodes.length && session.data) {
    nodes.push(h('div', { class: 'welcome' },
      h('div', { class: 'welcome-hero' },
        h('span', { class: 'welcome-badge' }, 'Deterministic Policy Engine · Chaos Saga'),
        h('h2', {}, 'Autonomous triage. Human-gated execution.'),
        h('p', {}, 'Launch a scenario below or inspect any of the 30 seeded orders. Python owns every rupee and rule override; nothing moves until you click Confirm.')),
      h('div', { class: 'bento-grid' }, presets.map(bentoCard))));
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
    h('p', {}, h('b', {}, `Pending Approval · ${p.order_id}`), h('span', {}, `${money(p.refund_paise)} staged (${human(p.reason)})`)),
    h('button', { type: 'button', class: 'btn primary', 'data-focus': 'pending', onclick: () => openApproval(p.id) }, 'Review & Approve'));
}

/* ---------- Rendering: Live Ledger ---------- */

function row(key, id, title, subtitle, amount, badges, ...detail) {
  return disclosure(key,
    h('span', { class: 'ledger-row' },
      h('span', { class: 'row-id' }, id),
      h('span', { class: 'row-main' }, h('b', {}, title), h('small', {}, subtitle)),
      h('span', { class: 'row-right' },
        amount && h('span', { class: 'row-amount' }, amount),
        h('span', { class: 'row-badges' }, badges))),
    h('div', { class: 'row-detail' }, ...detail));
}

function orderRow(o) {
  const tone = o.status === 'REFUNDED' ? 'good' : o.status === 'CANCELLED' ? 'bad' : 'plain';
  const tierTone = o.tier === 'ENTERPRISE' ? 'violet' : o.tier === 'VIP' ? 'info' : null;
  return row(`order-${o.order_id}`, o.order_id, o.item_name, `${o.customer_name} · ${human(o.tier)} · ${o.region}`,
    money(o.total_paid_paise),
    [
      chip(human(o.status), tone),
      tierTone && chip(o.tier, tierTone),
      o.fraud_hold && chip('Fraud', 'bad'),
      o.chargeback_active && chip('Chargeback', 'bad'),
      o.chaos_scenario !== 'NONE' && chip('Chaos', 'warn'),
    ],
    pairs([
      ['Account', o.account_id], ['Category', human(o.category)], ['Item Price', money(o.item_price_paise)],
      ['Shipping', money(o.shipping_paise)], ['Payment', human(o.payment_status)], ['Order Date', o.order_date],
      ['Delivered', o.delivered_date ?? 'Not delivered'], ['Promised', o.promised_delivery_date ?? 'None'],
      ['Shipment', human(o.shipment_status ?? 'none')], ['Carrier', o.carrier ?? 'None'],
      ['Opened', o.opened ? 'Yes' : 'No'], ['Defect Verified', o.defect_verified ? 'Yes' : 'No'],
      ['90d Refunds', o.refund_count_90d], ['Chaos Fixture', human(o.chaos_scenario)],
    ], 'meta-grid'),
    h('button', {
      type: 'button', class: 'btn', 'data-focus': `ask-${o.order_id}`,
      onclick: () => {
        $('messageInput').value = `Please check refund eligibility for ${o.order_id}.`;
        setView('chat');
        $('messageInput').focus();
      },
    }, `Triage ${o.order_id} →`));
}

function refundRow(r) {
  return row(`refund-${r.refund_id}`, r.order_id, r.refund_id, `${human(r.reason)} · ${new Date(r.created_at).toLocaleString('en-IN')}`,
    money(r.amount_paise), [chip(human(r.status), r.status === 'COMPLETED' ? 'good' : 'warn')],
    pairs([
      ['Proposal', r.proposal_id ?? 'Seeded record'], ['Gateway Txn', mono(r.gateway_txn_id)],
      ['Idempotency Key', mono(r.idempotency_key)], ['Restocking Fee', money(r.restocking_fee_paise)],
      ['Shipping Refunded', money(r.shipping_refund_paise)],
    ], 'meta-grid'),
    ruleList('Applied Rules', r.applied_rules, 'good'));
}

function escalationRow(e) {
  return row(`esc-${e.escalation_id}`, e.order_id ?? 'General', e.escalation_id, human(e.reason_code), '',
    [chip(e.proposal_id ? 'Manual Ops' : 'Review', e.proposal_id ? 'bad' : 'warn')],
    h('p', { class: 'decision-summary' }, e.summary),
    pairs([['Proposal', e.proposal_id ?? 'None'], ['Created', new Date(e.created_at).toLocaleString('en-IN')]], 'meta-grid'));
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
    button.querySelector('.tab-count').textContent = data ? data[button.dataset.tab].length : '0';
  }
  const filtersEl = $('orderFilters');
  filtersEl.hidden = view.tab !== 'orders';
  if (!filtersEl.hidden) {
    filtersEl.replaceChildren(...Object.keys(ORDER_FILTERS).map((name) => h('button', {
      type: 'button',
      class: `filter-chip ${view.filter === name ? 'active' : ''}`,
      onclick: () => { view.filter = name; renderLedger(); },
    }, name)));
  }

  const box = $('ledger');
  if (!data) return box.replaceChildren(h('p', { class: 'empty' }, 'Loading sandbox ledger…'));
  const query = view.query.trim().toLowerCase();
  let items = data[view.tab];
  if (view.tab === 'orders') items = items.filter(ORDER_FILTERS[view.filter]);
  items = items.filter((item) => !query || searchText(item).includes(query));

  const builders = {
    orders: orderRow,
    refunds: refundRow,
    escalations: escalationRow,
    proposals: (p) => proposalCard(p, 'ledger'),
  };
  const empty = query || (view.tab === 'orders' && view.filter !== 'All')
    ? 'No matching records.'
    : `No ${view.tab} yet — run a triage turn to see live mutations here.`;
  box.replaceChildren(...(items.length ? items.map(builders[view.tab]) : [h('p', { class: 'empty' }, empty)]));
}

/* ---------- Rendering: Approval & Receipt Modal ---------- */

function moneyTable(p) {
  return h('div', { class: 'money-card' }, h('table', { class: 'money' }, h('tbody', {}, [
    ['Merchandise (gross)', money(p.gross_paise)],
    ['Restocking fee', `− ${money(p.fee_paise)}`],
    ['Shipping refunded', `+ ${money(p.shipping_refund_paise)}`],
    ['Net Refund', money(p.refund_paise)],
  ].map(([k, v]) => h('tr', {}, h('th', { scope: 'row' }, k), h('td', {}, v))))));
}

function outcomeSection(p) {
  const receipt = receiptFor(p);
  const response = session.receipts.get(p.id);
  if (p.status === 'SUCCEEDED') {
    return h('section', { class: 'outcome good' },
      h('h3', {}, 'Refund Settled'),
      pairs([
        ['Settled Amount', money(receipt.settledPaise), 'good'],
        ['Refund ID', mono(receipt.refundId)],
        ['Gateway Transaction', mono(receipt.gatewayId)],
        ['Gateway Attempts', p.attempts === 3 ? '3 (recovered from 503)' : String(p.attempts)],
        ['Idempotency Key', mono(p.idempotency_key)],
        response?.replayed && ['Replay Flag', chip('replayed: true', 'info')],
      ]));
  }
  if (p.status === 'ESCALATED') {
    return h('section', { class: 'outcome bad', role: 'alert' },
      h('h3', {}, 'Partial Failure — Manual Finance Action Required'),
      receipt.message && h('p', { class: 'muted' }, receipt.message),
      pairs([
        ['Outcome Code', mono(p.outcome_code), 'bad'],
        ['Shipment Status', mono(receipt.shipment)],
        ['Refund Status', mono(receipt.refundStatus), 'bad'],
        ['Refund ID', mono(receipt.refundId ?? 'null')],
        ['Settled Amount', money(receipt.settledPaise), 'bad'],
        ['Proposed (Unsettled)', money(p.refund_paise)],
        ['Gateway Attempts', String(p.attempts)],
        ['Idempotency Key', mono(p.idempotency_key)],
        ['Escalation Ticket', mono(receipt.escalationId), 'bad'],
      ]));
  }
  if (p.status === 'EXECUTING') {
    return h('section', { class: 'outcome info' },
      h('h3', {}, session.stuck.has(p.id) ? 'Still Executing Past 60s Lease' : 'Executing Saga'),
      h('p', { class: 'muted' }, `Phase: ${human(p.execution_phase)} · Attempts: ${p.attempts}`),
      session.stuck.has(p.id) && h('button', {
        type: 'button', class: 'btn primary', disabled: session.busy.has(p.id),
        onclick: () => approve(p.id),
      }, 'Retry Same Proposal Approval'));
  }
  const why = p.status === 'PENDING'
    ? (isExpired(p) ? 'This proposal expired. Stage a new one in chat.' : 'Not the active pending proposal.')
    : `Status is ${p.status}. Zero funds moved.`;
  return h('section', { class: 'outcome' }, h('p', {}, why), p.outcome_code && h('p', {}, mono(p.outcome_code)));
}

function replaySection(p) {
  if (!['SUCCEEDED', 'ESCALATED'].includes(p.status)) return null;
  const replay = session.replays.get(p.id);
  const refundRows = session.data.refunds.filter((r) => r.order_id === p.order_id).length;
  return h('section', { class: 'replay' },
    h('h3', {}, 'Idempotency Verification'),
    h('p', { class: 'muted' }, 'Click below to re-submit the exact same approval and verify zero duplicate charges.'),
    h('button', {
      type: 'button', class: 'btn', disabled: session.busy.has(p.id) || session.dead,
      'data-focus': 'replay', onclick: () => approve(p.id, { replay: true }),
    }, session.busy.has(p.id) ? 'Replaying…' : 'Test Idempotent Replay (2×)'),
    replay && h('div', { class: 'notice good' }, pairs([
      ['replayed', mono(replay.replayed)],
      ['Replays Verified', String(replay.count)],
      ['Status', replay.status],
      ['Refund ID', mono(replay.refund_id ?? 'null')],
      [`Ledger Refunds (${p.order_id})`, String(refundRows)],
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
  const minutes = Math.max(0, Math.floor((Date.parse(p.expires_at) - Date.now()) / 60000));

  dialog.replaceChildren(
    h('header', { class: 'sheet-head' },
      h('div', {},
        h('h2', { id: 'approveTitle' }, confirming ? `Approve ${p.order_id} Execution` : `${p.order_id} Receipt`),
        h('p', {}, `${p.id} · ${human(p.reason)}`)),
      chip(human(shown), STATUS_TONE[shown] ?? 'plain')),
    h('div', { class: 'sheet-body' },
      !confirming && outcomeSection(p),
      note && h('p', { class: 'notice warn' }, note),
      h('div', { class: 'actions' },
        chip(p.chaos_mode ? 'Chaos Mode: ON (Frozen at staging)' : 'Chaos Mode: OFF (Frozen)', p.chaos_mode ? 'warn' : 'plain')),
      h('h3', {}, confirming ? 'Execution pipeline (preview)' : 'Execution pipeline'),
      sagaBlock(p, 'modal'),
      confirming && blastRadius(p),
      h('h3', {}, 'Where the money goes'),
      waterfall({ gross: p.gross_paise, fee: p.fee_paise, ship: p.shipping_refund_paise, net: p.refund_paise }),
      ruleLadder(p.applied_rules, p.overridden_rules),
      pairs([['Idempotency Key', mono(p.idempotency_key)]]),
      confirming && h('p', { class: 'muted' }, `Expires in ~${minutes} min. Global Chaos toggle only affects future turns.`),
      replaySection(p)),
    h('footer', { class: 'sheet-foot' },
      h('button', { type: 'button', class: 'btn ghost', 'data-focus': 'dialog-close', onclick: closeDialogs }, confirming ? 'Decide Later' : 'Close'),
      h('button', {
        type: 'button', class: 'link', 'data-focus': 'dialog-trace',
        onclick: () => openTrace(null, p),
      }, 'Execution Trace →'),
      confirming && h('button', {
        type: 'button', class: 'btn danger', disabled: busy, 'data-focus': 'reject', onclick: () => reject(p.id),
      }, 'Reject'),
      confirming && h('button', {
        type: 'button', class: 'btn primary', disabled: busy, 'data-focus': 'confirm', onclick: () => approve(p.id),
      }, busy ? 'Executing…' : `Confirm ${money(p.refund_paise)}`)));
  dialog.querySelector('.sheet-body').scrollTop = scroll;
}

/* ---------- Execution Trace Drawer ---------- */

function openTrace(response, proposal) {
  const id = proposal?.id;
  const sources = [
    ['Phase 1: Agent Triage', response?.chat_trace_id ?? proposal?.chat_trace_id],
    ['Phase 2: Execution & Retries', proposal?.approval_trace_id ?? session.receipts.get(id)?.approval_trace_id],
    ['Replay Attempt', session.replays.get(id)?.trace_id],
  ].filter(([, traceId]) => traceId);
  if (!sources.length) return;
  const dialog = $('traceDialog');
  if (!dialog.open) dialog.showModal();
  const preferred = !response && sources.find(([label]) => label.startsWith('Phase 2'));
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
  body.replaceChildren(h('p', { class: 'empty' }, 'Loading trace events…'));
  try {
    const { data } = await api('GET', `/api/traces/${encodeURIComponent(traceId)}`);
    if (current !== session || seq !== current.traceSeq) return;
    body.replaceChildren(...[
      h('p', { class: 'muted' }, `${data.events.length} events · trace `, mono(data.trace_id)),
      sagaFromEvents(data.events, data.trace_id),
      data.events.length
        ? h('ol', { class: 'events' }, data.events.map(traceEvent))
        : h('p', { class: 'empty' }, 'No events recorded for this trace.'),
    ].filter(Boolean));
  } catch (error) {
    if (error instanceof Stale || seq !== current.traceSeq) return;
    if (error.status === 404 || error.status === 410 || error.code === 'SESSION_REQUIRED') await handleError(error);
    else body.replaceChildren(h('p', { class: 'notice bad' }, error.message));
  }
}

function retrievalDetails(details) {
  const hits = details.hits ?? [];
  const maxScore = Math.max(...hits.map((x) => Number(x.score || 0)), 0.0001);
  const scoreLabel = String(details.effective_mode || '').toLowerCase() === 'hybrid' ? 'RRF' : 'Score';
  return [
    pairs([
      ['Requested Mode', details.requested_mode],
      ['Effective Mode', details.effective_mode],
      details.fallback_used && ['Fallback Reason', details.fallback_reason ?? 'Unavailable', 'bad'],
    ]),
    h('ul', { class: 'hits' }, hits.map((hit) => {
      const pct = Math.min(100, Math.max(8, Math.round((Number(hit.score || 0) / maxScore) * 100)));
      return h('li', {},
        h('div', { class: 'hit-top' },
          h('strong', {}, hit.section_id),
          h('span', { class: 'hit-scores' },
            `${scoreLabel} ${Number(hit.score).toFixed(4)} · BM25 ${Number(hit.bm25_score).toFixed(2)} · Cos ${hit.cosine_score === null ? 'n/a' : Number(hit.cosine_score).toFixed(3)}`)),
        h('div', { class: 'score-bar' }, h('div', { class: 'score-fill', style: `width:${pct}%` })),
        h('p', { class: 'hit-excerpt' }, hit.excerpt));
    })),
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
    h('div', { class: 'event-head' }, h('b', {}, human(e.event_type)), chip(e.status, tone)),
    h('p', { class: 'muted' }, `#${e.sequence} · ${e.component}`
      + `${e.attempt ? ` · attempt ${e.attempt}` : ''} · +${duration(e.elapsed_ms)} · ${duration(e.duration_ms)} · ${clock(e.created_at)}`),
    details.backoff_ms ? h('p', { class: 'muted' }, `Backoff sleep: ${details.backoff_ms}ms before next attempt`) : null,
    details.error ? h('p', { class: 'alert-line' }, details.error) : null,
    e.event_type === 'KB_RETRIEVAL' && retrievalDetails(details),
    Object.keys(details).length ? h('details', {}, h('summary', {}, 'Inspect JSON'), h('pre', {}, prettyJson(details))) : null);
}

/* ---------- Wiring & Event Listeners ---------- */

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
$('messageInput').addEventListener('input', (event) => {
  event.target.style.height = '';
  event.target.style.height = `${Math.min(event.target.scrollHeight, 120)}px`;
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
$('traceDialog').addEventListener('click', (event) => {
  if (event.target === $('traceDialog')) $('traceDialog').close();
});
$('approveDialog').addEventListener('click', (event) => {
  if (event.target === $('approveDialog') && !(session.dialogId && session.busy.has(session.dialogId))) {
    $('approveDialog').close();
  }
});
$('approveDialog').addEventListener('close', () => {
  if ($('approveDialog').open) return;
  session.dialogId = null;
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
