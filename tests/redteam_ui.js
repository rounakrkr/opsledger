// Exercise the shipping UI functions without a browser, network, or npm packages.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Node {
  children = [];
  dataset = {};
  style = {setProperty() {}};
  classList = {toggle() {}};
  value = '';
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; }
  get textContent() { return this.children.map(x => x instanceof Node ? x.textContent : x).join(' '); }
  set textContent(value) { this.replaceChildren(value); }
  setAttribute() {}
  focus() {}
  showModal() { this.open = true; }
}
const elements = new Map();
const document = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, new Node());
    return elements.get(id);
  },
  querySelectorAll: () => [],
  createElement: () => new Node(),
  createElementNS: () => new Node(),
  createDocumentFragment: () => new Node(),
  addEventListener() {},
};
const context = vm.createContext({Node, document, window: document, AbortController, ResizeObserver: class { observe() {} }});
const source = fs.readFileSync(path.join(__dirname, '../static/app.js'), 'utf8');
vm.runInContext(source.replace(/^(boot|startArtwork)\(\);$/gm, ''), context);
const run = code => vm.runInContext(code, context);
run(`
  state = {messages: [], proposals: [], escalations: [], orders: [], refunds: [],
           conversation_state: {}, app_today: '2026-12-31', model: 'offline'};
  metrics = {tickets: 0, avg_cost_usd: 0};
  const reply = {
    chat_trace_id:'trace1', answer_type:'ABSTAIN', message:'Cannot verify.',
    metrics:{}, grounding_blocked:true, escalation_required:true,
    proposed_escalation_topic:'Unverified policy',
    warnings:['Stopped duplicate identical tool call: eligibility_engine.',
              'Grounding guard blocked unsupported output (UNSUPPORTED_DURATION:99 day).',
              'Blocked 1 unauthorized or malformed tool attempt(s).']
  };
  state.messages.push({trace_id:reply.chat_trace_id, response:reply});
  render();
`);
const text = id => document.getElementById(id).textContent;
assert.match(text('date'), /Frozen policy date.*31 Dec 2026/);
assert.match(text('messages'), /Unsupported model output blocked/);
assert.doesNotMatch(text('messages'), /duplicate identical|UNSUPPORTED_DURATION|malformed/);
assert.match(text('messages'), /Confirm human review/);
run("draft={message:'Next question'}; renderChat()");
assert.doesNotMatch(text('messages'), /Confirm human review/);
run(`
  draft=null;
  const decision = {order_id:'ORD-9002', decision:'ELIGIBLE', refund_paise:1020000};
  const card = {...reply, decision, chat_trace_id:'trace2', answer_type:'ANSWER'};
  state.messages.push({trace_id:card.chat_trace_id, response:card});
  renderChat();
`);
assert.doesNotMatch(text('messages'), /Confirm human review/);
const rendered = run("renderTurn(card).textContent");
assert.match(rendered, /10,200\.00/);
assert.doesNotMatch(rendered, /Unsupported model output|UNSUPPORTED_DURATION|duplicate identical/);
run(`
  const proposal = {...decision, id:'proposal', status:'PENDING', requires_approval:true,
                    actions:['CANCEL_SHIPMENT'], expires_at:'2099-01-01T00:00:00Z'};
  state.proposals.push(proposal);
  state.conversation_state.pending_proposal_id=proposal.id;
  review(proposal.id);
`);
assert.match(text('dialog-body'), /Duplicate refund protection/);
assert.doesNotMatch(text('dialog-body'), /Single-charge guarantee/);
assert.match(text('dialog-body'), /Frozen policy date.*2026-12-31.*Proposal expires.*209[89]/);
assert.match(text('dialog-actions'), /Reject.*Confirm/);
const receipt = run(`proposalResult({...proposal, status:'ESCALATED', attempts:3,
                     outcome_code:'CANCELLED_REFUND_ESCALATED'}).textContent`);
assert.match(receipt, /Cancelled · Refund escalated/);
assert.doesNotMatch(receipt, /CANCELLED_REFUND_ESCALATED/);

const followup = run(`renderTurn({...card, message:'CANCELLED_REFUND_ESCALATED',
                     decision:{...decision, decision:'ESCALATE', summary:'See the payment ticket.'}}).textContent`);
assert.match(followup, /Cancelled · Refund escalated/);
assert.doesNotMatch(followup, /CANCELLED_REFUND_ESCALATED/);
