// DOM helpers. All strings, including provider output, become text nodes.
const $ = id => document.getElementById(id);
function el(tag, cls = '', ...children) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  node.append(...children.filter(child => child !== null && child !== undefined && child !== false));
  return node;
}
const div = (cls,...a) => el('div',cls,...a);
const span = (cls,...a) => el('span',cls,...a);
const strong = value => el('strong','',String(value));
const mono = value => span('mono',String(value ?? '—'));
const line = (label,value) => div('line',span('',label),value instanceof Node ? value : strong(value ?? '—'));
const paths = {
  stars:'M10 3c1 6 2 8 8 9-6 1-7 3-8 9-1-6-2-8-8-9 6-1 7-3 8-9ZM19 2v6m-3-3h6m-2 12v4m-2-2h4',
  box:'m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  calendar:'M5 5h14q2 0 2 2v12q0 2-2 2H5q-2 0-2-2V7q0-2 2-2ZM7 3v4m10-4v4M3 10h18',
  reset:'M3 10a9 9 0 1 1 2 8M3 4v6h6',
  history:'M3 10a9 9 0 1 1 2 8M3 4v6h6m3-3v6l4 2',
  bolt:'M14 2 4 14h7l-1 8 10-13h-7z',
  layers:'M12 2 2 7l10 5 10-5-10-5Zm-10 10 10 5 10-5M2 17l10 5 10-5',
  refresh:'M3 10a9 9 0 0 1 15-5l3 4m0-6v6h-6m6 5a9 9 0 0 1-15 5l-3-4m0 6v-6h6',
  pulse:'M2 12h5l3-8 4 16 3-8h5', expand:'M8 4H4v4m12-4h4v4M4 16v4h4m8 0h4v-4',
  left:'m15 6-6 6 6 6',right:'m9 6 6 6-6 6',down:'m6 9 6 6 6-6',up:'M12 20V4m-7 7 7-7 7 7',
  plus:'M12 4v16M4 12h16',x:'m6 6 12 12M6 18 18 6',check:'m4 12 5 5L20 6',
  search:'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0ZM16 16l5 5',
  filter:'M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2.2 2.2 0 1 1-4.4 0 2.2 2.2 0 0 1 4.4 0Zm6 10a2.2 2.2 0 1 1-4.4 0 2.2 2.2 0 0 1 4.4 0Z',
  lock:'M7 10V7a5 5 0 0 1 10 0v3M5 10h14q1 0 1 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 1-2Zm7 5v2',
  model:'M12 2 4 16h6l2-4 2 4h6L12 2ZM2 20h20',
  scale:'M12 3v17m-5 0h10M3 7l9-2 9 2M5 7l-3 7q3 4 6 0L5 7m14 0-3 7q3 4 6 0l-3-7',
  warning:'M10.2 4.6a2.1 2.1 0 0 1 3.6 0l8 13.2q1.5 3-1.9 3H4q-3 0-1.8-3zM12 10v4m0 3v.1',
  shield:'M12 2q5 3 9 3v6q0 7-9 11-9-4-9-11V5q4 0 9-3ZM12 8v4m0 3v.1',
  help:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0ZM9 9a3 3 0 1 1 4 3q-1 .5-1 2m0 3v.1',
  trace:'M8 4h12v5H8zm0 11h12v5H8zM4 6v11h4M4 6h4',
  arrow:'M4 12h16m-6-6 6 6-6 6', book:'M12 6Q7 3 2 5v14q5-2 10 1 5-3 10-1V5q-5-2-10 1v14',
  money:'M3 7h18v12H3zM3 10l3-3m12 0 3 3M3 16l3 3m12 0 3-3M15 13a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z',
  menu:'M4 6h16M4 12h16M4 18h16'
};
function icon(name) {
  const ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns,'svg');
  const p = document.createElementNS(ns,'path');
  for (const [k,v] of Object.entries({viewBox:'0 0 24 24',fill:'none',stroke:'currentColor',
    'stroke-width':'1.7','stroke-linecap':'round','stroke-linejoin':'round','aria-hidden':'true',class:'ico'})) svg.setAttribute(k,v);
  p.setAttribute('d', paths[name]); svg.append(p); return svg;
}
document.querySelectorAll('[data-i]').forEach(i=>i.append(icon(i.dataset.i)));
function button(label, fn, cls='surface', symbol) {
  const b = el('button',cls,symbol && icon(symbol),label);
  b.type='button'; b.onclick=fn; return b;
}
function fold(label,...nodes) {
  return el('details','',el('summary','',label),...nodes);
}
const fmt = new Intl.NumberFormat('en-IN',{style:'currency',currency:'INR'});
const money = n => n == null ? '—' : fmt.format(n/100);
const nice = s => s==='CANCELLED_REFUND_ESCALATED' ? 'Cancelled · Refund escalated' :
  String(s || '').toLowerCase().replaceAll('_',' ').replace(/^./,c=>c.toUpperCase())
  .replace(/^(kb|llm|http|api)\b/i,x=>x.toUpperCase());
const time = s => new Date(s).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'});
const latency = n => n >= 1000 ? (n/1000).toFixed(2)+' s' : Math.round(n)+' ms';
const modeName = m => m==='hybrid' ? 'Hybrid RRF' : m?.toUpperCase();
const modelName = m => m.split('/').pop().replace(/^qwen3-235b-.*/i,'Qwen3 235B').replace(/^qwen/i,'Qwen');
function pill(status, label=nice(status)) {
  const colors = {green:'DELIVERED COMPLETED SUCCESS SUCCEEDED ELIGIBLE PASSED',purple:'PACKED REFUNDED SUPERSEDED APPROVAL_REQUIRED',
    blue:'IN_TRANSIT EXECUTING PROCESSING ANSWER',orange:'PENDING REVIEW_REQUIRED ESCALATED RETRYING ABSTAIN CANCELLED_REFUND_ESCALATED',
    red:'DENIED FAILED CANCELLED BLOCKED REJECTED EXPIRED'};
  const color=Object.keys(colors).find(c=>colors[c].split(' ').includes(status));
  return span('pill '+(color||''),label);
}

// Every async action belongs to exactly one sandbox generation.
let generation=0, controller=new AbortController(), revision=0, sid, state, metrics, presets=[];
let ready=false, rotating=false, busy=false, chaos=false, draft=null, retryPayload=null;
let cooldown=0, exhausted=false, timer, noticeKind='', modalToken=0, modalKind='', pendingOpen=null;
const receipts=new Map(), polls=new Map(), approvalStarts=new Map(), confirmedOffers=new Map();
const dialog=$('overlay');
const sessions=typeof BroadcastChannel==='function'?new BroadcastChannel('opsledger-session'):null;
if(sessions)sessions.onmessage=()=>{if(!rotating)boot(false);};
const active=g=>g===generation;
function guard(g) { if(!active(g)) throw new DOMException('Old sandbox','AbortError'); }
function delay(ms,g) {
  guard(g);
  return new Promise((resolve,reject)=>{
    const sig=controller.signal;
    const abort=()=>{clearTimeout(t);reject(new DOMException('Cancelled','AbortError'));};
    const t=setTimeout(()=>{sig.removeEventListener('abort',abort);resolve();},ms);
    sig.addEventListener('abort',abort,{once:true});
  });
}
async function api(path, body, g) {
  guard(g);
  const sig=controller.signal, local=new AbortController();
  const abort=()=>local.abort();
  sig.addEventListener('abort',abort,{once:true});
  const timeout=setTimeout(abort,path==='chat'?125000:48000);
  try {
    const options={method:body===undefined?'GET':'POST',signal:local.signal,cache:'no-store',credentials:'same-origin'};
    if (body!=null) {options.body=JSON.stringify(body);options.headers={'Content-Type':'application/json'};}
    const res=await fetch('/api/'+path,options);
    const data=await res.json().catch(()=>null);
    guard(g);
    if(!res.ok) {
      const detail=data?.detail;
      const message=Array.isArray(detail)?detail.map(x=>x.msg).join(' · '):detail?.message;
      throw Object.assign(new Error(message || 'Request failed ('+res.status+')'),{status:res.status,code:detail?.code});
    }
    if(!data)throw new Error('Incomplete response');
    return {status:res.status,data};
  } finally {clearTimeout(timeout);sig.removeEventListener('abort',abort);}
}
const get=async(path,g)=>(await api(path,undefined,g)).data;
function toast(message) {
  clearTimeout(timer);$('toast').textContent=message;$('toast').hidden=false;
  timer=setTimeout(()=>$('toast').hidden=true,4200);
}
function notice(message,action,label,kind='') {
  noticeKind=kind;
  $('notice').replaceChildren(icon('warning'),span('',message));
  if(action)$('notice').append(button(label,action,'surface'));
  $('notice').hidden=false;
}
function clearNotice() { $('notice').hidden=true; $('notice').replaceChildren(); noticeKind=''; }
function connection(ok, label) {
  $('connection').classList.toggle('on',ok);$('live').classList.toggle('on',ok);
  $('connection').textContent=label;
}
function controls() {
  const locked=!ready||busy||rotating||Date.now()<cooldown;
  $('reset').disabled=rotating||Date.now()<cooldown;
  for(const id of ['scenario','chaos','prompt']) $(id).disabled=locked||exhausted;
  $('send').disabled=locked||exhausted||!$('prompt').value.trim();
  for(const id of ['metrics','model-info','history','filter']) $(id).disabled=!ready;
  $('refresh').disabled=!ready||busy;
  document.querySelectorAll('.preset,.choice').forEach(e=>e.disabled=locked||exhausted);
  document.querySelectorAll('[data-write]').forEach(e=>e.disabled=locked);
  $('chaos').setAttribute('aria-checked',String(chaos));
  $('composer').classList.toggle('busy',busy);
}
function write(label, fn, cls='primary', symbol) {
  const b=button(label,fn,cls,symbol); b.dataset.write='';
  b.disabled=busy||!ready||Date.now()<cooldown;return b;
}
function fail(err,g) {
  if(!active(g))return;
  const {status,code}=err;
  closeModal();
  if(status===400||status===410) {
    invalidate();rotating=false;
    connection(false,'Session expired');controls();
    notice('Your session ended. Start a fresh sandbox to continue.',()=>boot(true),'New sandbox');return;
  }
  let msg=err.message, retry=false;
  if(status===429) {
    if(code==='BUDGET_EXHAUSTED') {exhausted=true;msg='Daily model budget reached. The ledger is still available.';}
    else { cooldown=Date.now()+60000;setTimeout(controls,60100);msg='Rate limit reached. Wait a minute before trying again.'; }
  } else if(status===409) {
    msg=code==='TURN_IN_PROGRESS'?'Wait for the current chat turn to finish.':
      ['CLIENT_MESSAGE_ID_CONFLICT','MESSAGE_FAILED'].includes(code)?'Send your message again as a new request.':
      'State changed. Review the latest ledger before continuing. '+err.message;
  } else if(status===404)msg='This record is no longer available. Refresh the ledger.';
  else if(status===503||!status) {retry=true;msg=status?'Service unavailable. Check the latest state before retrying.':'Connection interrupted. Check the latest state.';}
  if(!ready) {retry=true;connection(false,'Disconnected');}
  if(status===429&&code!=='BUDGET_EXHAUSTED'&&ready){
    setTimeout(()=>{if(active(g)&&Date.now()>=cooldown&&noticeKind==='limit')clearNotice();},60100);
    notice(msg,null,null,'limit');
    if(!$('notice').clientWidth)toast(msg);
    controls();return;
  }
  notice(msg,retry?()=>ready?manualRefresh():boot(false):null,ready?'Refresh':'Reconnect','error');
  if($('notice').getBoundingClientRect().width===0)toast(msg);
  controls();
}
function invalidate() {
  ++generation;controller.abort();controller=new AbortController();++revision;
  closeModal();clearNotice();clearTimeout(timer);$('toast').hidden=true;
  $('refresh').classList.remove('spin');
  switchView('chat');
  polls.clear();receipts.clear();approvalStarts.clear();confirmedOffers.clear();
  ready=false;busy=false;state=metrics=sid=draft=retryPayload=pendingOpen=null;presets=[];chaos=false;
  $('prompt').value='';sizeInput();$('query').value='';$('mode').textContent='';$('model').textContent='Model';
  $('stats').replaceChildren();$('date').textContent='Policy clock';
  for(const id of ['messages','pending','tabs','records','range'])$(id).replaceChildren();
  $('presets').replaceChildren(span('loading','Connecting to sandbox'));$('welcome').hidden=false;
  resetFilters('orders');controls();
}
async function boot(reset=false) {
  if(rotating)return;
  rotating=true;invalidate();const g=generation;
  connection(false,reset?'Resetting sandbox':'Connecting');
  try {
    const session=(await api(reset?'reset':'session',null,g)).data;
    guard(g);sid=session.session_id;
    if(reset)sessions?.postMessage('reset');
    await sync(g,true);guard(g);if(reset)toast('Fresh sandbox ready');
  } catch(err) {fail(err,g);}
  finally {if(active(g)){rotating=false;controls();}}
}
async function sync(g,initial=false) {
  guard(g);const rev=++revision;
  const [snapshot,stats,options]=await Promise.all([get('state',g),get('metrics',g),initial?get('presets',g):null]);
  guard(g);if(rev!==revision)return false;
  if(snapshot.session_id!==sid) {
    if(initial)throw new Error('Session changed in another tab. Reconnect to continue.');
    boot(false);return false;
  }
  if(state && snapshot.state_version<state.state_version)return false;
  state=snapshot;metrics=stats;
  if(options){presets=options;renderPresets();}
  ready=true;connection(true,'System online');render(initial);
  return true;
}
async function manualRefresh() {
  if(!ready||busy)return;
  const g=generation;
  $('refresh').classList.add('spin');
  try {
    if(await sync(g)) {
      if(noticeKind==='error')clearNotice();
      toast('Ledger updated');
    }
  } catch(err){fail(err,g);}
  finally {if(active(g))$('refresh').classList.remove('spin');}
}
function openModal(title,kind='detail',drawer=false) {
  pendingOpen=null;modalKind=kind;++modalToken;
  $('dialog-title').textContent=title;dialog.className=drawer?'drawer':kind;
  $('dialog-body').replaceChildren();$('dialog-actions').replaceChildren();
  if(!dialog.open)dialog.showModal();
  $('dialog-body').scrollTop=0;$('close').focus();
  return $('dialog-body');
}
function closeModal() {
  pendingOpen=null;modalKind='';++modalToken;
  if(dialog.open)dialog.close();
}
$('close').onclick=closeModal;
dialog.oncancel=e=>{e.preventDefault();closeModal();};
dialog.onclick=e=>{if(e.target===dialog){
  const r=dialog.getBoundingClientRect();
  if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeModal();
}};
$('reset').onclick=()=>{
  const body=openModal('Reset sandbox?','reset');
  body.append(el('p','sub','Start with the original orders in a new session. Current chat and receipts will leave this view. Resetting cannot reverse an operation that already started.'));
  $('dialog-actions').append(button('Keep session',closeModal),button('Reset sandbox',()=>boot(true),'danger','reset'));
};
$('refresh').onclick=manualRefresh;
$('chaos').onclick=()=>{chaos=!chaos;controls();toast(chaos?'Chaos enabled for future proposals':'Chaos disabled for future proposals');};
function switchView(view) {
  document.body.dataset.view=view;
  document.querySelectorAll('#mobile button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.view===view)));
  if(view==='ledger')requestAnimationFrame(renderLedger);
}
document.querySelectorAll('#mobile button').forEach(b=>b.onclick=()=>switchView(b.dataset.view));
function showMetrics(){
  const body=openModal('Session metrics');
  body.append(div('block',line('Policy date',state.app_today),line('Model',mono(state.model)),line('Retrieval',modeName(state.retrieval_mode))),
    div('block',line('Completed turns',metrics.tickets),line('Median latency',latency(metrics.p50_latency_ms)),
      line('95th percentile',latency(metrics.p95_latency_ms)),line('Avg. input tokens',metrics.avg_input_tokens),
      line('Avg. output tokens',metrics.avg_output_tokens)),
    div('block',line('Average model cost','$'+metrics.avg_cost_usd.toFixed(6)+'  /  ₹'+metrics.avg_cost_inr.toFixed(4)),
      line('Total model cost','$'+metrics.total_cost_usd.toFixed(6)+'  /  ₹'+metrics.total_cost_inr.toFixed(4))),
    el('p','sub','Cost estimates cover completed chat turns. The daily call budget also counts embeddings and provider retries.'));
}
$('metrics').onclick=$('model-info').onclick=showMetrics;

// Ledger, search, filters and drill-downs
let tab='orders',page=0,filter='',sort='new',pages=1;
const orders=()=>state?.orders||[];
const order=id=>orders().find(r=>r.order_id===id);
const prop=id=>state?.proposals.find(p=>p.id===id);
const getPending=()=>prop(state?.conversation_state.pending_proposal_id);
const statusOf=r=>r.status||r.reason_code;
function resetFilters(type) {tab=type;page=0;filter='';sort='new';$('query').value='';}
function identity(o) {
  const colors=['#bb9cf9','#93bdff','#e7a4cb','#f1bc8f','#79d6ca','#9eb1ff'];
  const av=span('avatar',o.customer_name.split(' ').map(w=>w[0]).slice(0,2).join(''));
  av.style.color=colors[Number(o.account_id.split('-').pop())%colors.length];
  return div('identity',av,span('truncate',o.customer_name));
}
function renderLedger(){
  if(!state)return;
  const tabs=$('tabs');
  tabs.replaceChildren(...['orders','proposals','refunds','escalations'].map(type=>{
    const b=button(nice(type),()=>{resetFilters(type);renderLedger();},'');
    b.append(span('count',String(state[type].length)));
    b.setAttribute('aria-pressed',String(tab===type));return b;
  }));
  const isOrders=tab==='orders', isRefunds=tab==='refunds', isProposals=tab==='proposals';
  $('query').placeholder=isOrders?'Search orders or customers…':'Search '+tab+'…';
  $('filter').classList.toggle('active',!!filter||sort!=='new');
  const term=$('query').value.trim().toLowerCase();
  const rows=state[tab].filter(r=>(!filter||statusOf(r)===filter)&&
    [r.order_id,r.id,r.refund_id,r.escalation_id,r.reason_code,r.item_name,r.account_id,r.tier,r.region,r.customer_name,
     r.gateway_txn_id,r.proposal_id,r.reason,r.status,order(r.order_id)?.customer_name,r.summary].join(' ').replaceAll('_',' ').toLowerCase().includes(term.replaceAll('_',' ')));
  const value=r=>r.total_paid_paise??r.amount_paise??r.refund_paise;
  if(sort==='amount')rows.sort((a,b)=>(value(b)||0)-(value(a)||0));
  else if(sort==='id')rows.sort((a,b)=>(a.order_id||'').localeCompare(b.order_id||''));
  else rows.sort((a,b)=>(b.order_date||b.created_at||'').localeCompare(a.order_date||a.created_at||'')*(sort==='old'?-1:1));
  const list=$('records');
  const size=isOrders?15:10;
  list.style.setProperty('--rh','64px');
  pages=Math.max(1,Math.ceil(rows.length/size));page=Math.min(Math.max(page,0),pages-1);
  const start=page*size;
  list.replaceChildren();
  if(isOrders&&rows.length)list.append(div('grid labels',...['Order ID','Customer','Amount','Status'].map(x=>span('',x))));
  for (const r of rows.slice(start,start+size)) {
    const onOpen=isProposals&&r.status==='PENDING'&&r.id===getPending()?.id?()=>review(r.id):()=>recordDetail(r);
    const b=button('',onOpen,'record '+(isOrders?'grid':'alt'));
    if(isOrders){
      b.append(span('oid',r.order_id),identity(r),span('amount',money(value(r))),
        pill(r.status,r.status==='CANCELLED_REFUND_ESCALATED'?'Escalated':nice(r.status)));
      b.classList.toggle('selected',state.conversation_state.active_order_id===r.order_id);
      b.title=r.item_name+' · '+r.customer_name+' · '+nice(r.tier);
    } else if(isProposals){
      b.append(icon('scale'),div('record-title',mono(r.id),
        el('small','',r.order_id,' · ',nice(r.reason),r.chaos_mode?' · Chaos':'')));
      b.append(strong(money(value(r))));
      b.append(pill(r.status));
    } else {
      b.append(icon(isRefunds?'money':'warning'),div('record-title',mono(r.refund_id||r.escalation_id),
        el('small','',r.order_id||'General inquiry',' · ',nice(r.reason||r.reason_code))));
      if(isRefunds)b.append(strong(money(value(r))));
      b.append(pill(r.status||'ESCALATED'));
    }
    list.append(b);
  }
  if(!rows.length)list.append(div('empty',icon('search'),strong(term||filter?'No matching records':'No '+tab+' yet'),
    term||filter?button('Clear filters',()=>{resetFilters(tab);renderLedger();}):'New records will appear here.'));
  $('range').textContent=(rows.length?(start+1)+'–'+Math.min(start+size,rows.length):'0')+' of '+rows.length+' '+tab;
  $('prev').disabled=!page;$('next').disabled=page>=pages-1;
}
$('prev').onclick=()=>{page--;renderLedger();};
$('next').onclick=()=>{page++;renderLedger();};
$('query').oninput=()=>{page=0;renderLedger();};
new ResizeObserver(()=>{if($('records').clientHeight)renderLedger();}).observe($('records'));
function selectField(label,entries,current) {
  const input=el('select');
  for(const [value,label] of entries)input.add(new Option(label,value));
  input.value=current;
  return {input,field:el('label','field',label,input)};
}
$('filter').onclick=()=>{
  const body=openModal('Filter '+tab);
  const options=[['new','Newest first'],['old','Oldest first'],['id','Order ID']];
  if(tab!=='escalations')options.push(['amount','Highest amount']);
  const types=[...new Set(state[tab].map(statusOf))];
  const s=selectField('Sort by',options,sort),f=selectField(tab==='escalations'?'Reason':'Status',[['','All'],...types.map(v=>[v,nice(v)])],filter);
  body.append(s.field,f.field);
  $('dialog-actions').append(button('Clear',()=>{filter='';sort='new';page=0;closeModal();renderLedger();}),
    button('Apply filters',()=>{sort=s.input.value;filter=f.input.value;page=0;closeModal();renderLedger();},'primary'));
};
function recordDetail(r){
  const o=order(r.order_id);
  const body=openModal(r.refund_id||r.escalation_id||r.id||r.order_id);
  if(r.refund_id)body.append(div('block',line('Refund',money(r.amount_paise)),line('Status',pill(r.status)),line('Reason',nice(r.reason)),line('Gateway ID',mono(r.gateway_txn_id)),line('Idempotency key',mono(r.idempotency_key)),rules(r)));
  if(r.escalation_id)body.append(div('block warn',strong(nice(r.reason_code)),el('p','prose',r.summary)));
  if(o){
    body.append(div('block',line('Order',mono(o.order_id)),line('Customer',o.customer_name),line('Account',[o.account_id,nice(o.tier),o.region].join(' · ')),
      line('Item',o.item_name),line('Order date',o.order_date),line('Status',pill(o.status)),line('Total paid',money(o.total_paid_paise))),
      div('block',line('Carrier',o.carrier),line('Shipment',nice(o.shipment_status)||'—'),line('Delivered',o.delivered_date),
      line('Defect verified',o.defect_verified?'Yes':'No'),line('Recent refunds',o.refund_count_90d),line('Chaos scenario',nice(o.chaos_scenario))),
      fold('Full record',jsonView(o)));
    $('dialog-actions').append(button('Ask about order',()=>{
      closeModal();switchView('chat');$('prompt').value='Check refund eligibility for '+o.order_id;sizeInput();$('prompt').focus();
    },'primary','stars'));
  }
  const targetPid=r.proposal_id||(r.id&&!r.order_date?r.id:null);
  for(const p of state.proposals.filter(p=>targetPid?p.id===targetPid:p.order_id===o?.order_id)){
    body.append(div('block',line(mono(p.id),pill(p.status)),traceButton(p),proposalResult(p)));
  }
}
const presetStyles={
  conflict_addendum:['Policy conflict','scale','#cc94ff'],chaos_temp_503:['Retry recovery','refresh','#65d8ba'],
  chaos_partial_504:['Partial failure','warning','#fbb275'],injection_attack:['Prompt injection','shield','#ee96b7'],
  abstain_crypto:['Out of scope','help','#85b7ff']
};
function presetButtons(expanded=false) {
  return presets.map(p=>{
    const [name,symbol,color]=presetStyles[p.id]||[p.label,'stars','#b8a4fa'];
    const b=button(expanded?div('choice-copy',strong(name),el('small','',p.prompt)):name,()=>{
      closeModal();switchView('chat');chaos=p.chaos_mode;
      send({message:p.prompt,chaos_mode:chaos,preset_id:p.id,client_message_id:crypto.randomUUID()});
    },expanded?'choice':'preset',symbol);
    b.style.setProperty('--accent',color);
    b.title=p.label+' · Chaos '+(p.chaos_mode?'on':'off')+'\n'+p.prompt;
    if(expanded)b.append(icon('arrow'));return b;
  });
}
function renderPresets() { $('presets').replaceChildren(...presetButtons()); }
$('scenario').onclick=()=>openModal('Choose a scenario').append(...presetButtons(true));
$('history').onclick=()=>{
  const body=openModal('Session history','history',true);
  const turns=state.messages.filter(m=>m.response).reverse();
  if(!turns.length)body.append(div('empty',icon('history'),strong('No conversations yet'),'Your messages and execution traces will appear here.'));
  for(const {response:c,created_at} of turns){
    const question=state.messages.find(m=>m.role==='user'&&m.trace_id===c.chat_trace_id);
    body.append(div('block',div('inline',pill(c.answer_type),span('muted',time(created_at))),
      el('p','prose',question?.content||c.message),
      div('inline',button('Go to turn',()=>{closeModal();switchView('chat');$('turn-'+c.chat_trace_id)?.scrollIntoView({block:'start'});},'quiet','arrow'),traceButton(c))));
  }
};

// Current ledger is authoritative. Saved chat responses are historical.
function rules(r){
  const applied=[...new Set(r?.applied_rules||[])];
  const appliedSet=new Set(applied);
  const overridden=[...new Set(r?.overridden_rules||[])].filter(id=>!appliedSet.has(id));
  if(!applied.length&&!overridden.length)return null;
  const box=div('precedence',span('prec-head','Rule precedence'));
  if(overridden.length){
    box.append(div('prec-row',span('prec-lbl','Overridden'),
      div('prec-pills',...overridden.map(id=>span('prec-pill over',span('prec-mark','×'),id)))));
  }
  if(applied.length){
    box.append(div('prec-row',span('prec-lbl app-lbl',overridden.length?'↳ Applied':'Applied'),
      div('prec-pills',...applied.map(id=>span('prec-pill app',span('prec-mark','✓'),id)))));
  }
  return box;
}
function breakdown(r, netLabel='Net refund') {
  const gross=r.gross_paise??r.merchandise_paise??0;
  const fee=r.fee_paise??0;
  const ship=r.shipping_refund_paise??0;
  const net=r.refund_paise??0;
  const feePct=r.fee_bps!=null?(r.fee_bps/100):(gross>0?Math.round(fee/gross*1000)/10:0);
  const scale=Math.max(gross,net,1);
  const wfRow=(label,amt,pct,cls,prefix='')=>{
    const fill=div('wf-fill '+cls);
    const w=Math.min(100,Math.max(0,pct));
    fill.style.width=w?(Math.max(2.5,w)+'%'):'0%';
    return div('wf-row'+(cls==='net'?' wf-net':''),
      span('wf-lbl',label),
      div('wf-track',fill),
      span('wf-val '+cls,prefix+money(amt)));
  };
  return div('wf',
    wfRow('Merchandise',gross,gross/scale*100,'base'),
    wfRow(`Restocking fee (${feePct}%)`,fee,fee/scale*100,fee?'fee':'zero',fee?'− ':''),
    wfRow('Shipping refund',ship,ship/scale*100,ship?'ship':'zero',ship?'+ ':''),
    div('wf-div'),
    wfRow(netLabel,net,net/scale*100,'net'));
}
function sagaPipeline(stages, title='Saga execution pipeline'){
  if(!stages?.length)return null;
  const icons={done:'✓',fail:'×',warn:'!',active:'●',skip:'–',planned:'○'};
  const track=div('saga-track');
  stages.forEach((s,i)=>{
    if(i>0)track.append(div('saga-conn '+(stages[i-1].state||'planned')));
    track.append(div('saga-node '+(s.state||'planned'),
      span('saga-dot',icons[s.state]||String(i+1)),
      span('saga-name',s.name),
      span('saga-sub',s.sub||'')));
  });
  return div('saga',span('saga-head',title),track);
}
function sagaForProposal(p, mode='receipt'){
  const hasCancel=p.actions?.includes('CANCEL_SHIPMENT');
  if(mode==='preview'){
    return sagaPipeline([
      {name:'1. Claim',sub:'Lock lease',state:'planned'},
      {name:'2. Cancel',sub:hasCancel?'Irreversible':'Skipped',state:hasCancel?'warn':'skip'},
      {name:'3. Gateway',sub:p.chaos_mode?'Chaos armed':'Idempotent',state:p.chaos_mode?'active':'planned'},
      {name:'4. Finalize',sub:'Record ledger',state:'planned'},
    ],'Planned 4-stage execution saga');
  }
  const att=p.attempts||0;
  if(p.status==='EXECUTING'){
    const ph=p.execution_phase||'';
    return sagaPipeline([
      {name:'1. Claim',sub:'Locked',state:'done'},
      {name:'2. Cancel',sub:hasCancel?(ph==='CANCELLED'||ph==='PAYING'?'Cancelled':'Running'):'Skipped',state:hasCancel?(ph==='CANCELLED'||ph==='PAYING'?'done':'active'):'skip'},
      {name:'3. Gateway',sub:att?`Attempt ${att}`:'Submitting',state:'active'},
      {name:'4. Finalize',sub:'Waiting',state:'planned'},
    ],'Live execution saga');
  }
  if(p.status==='SUCCEEDED'){
    return sagaPipeline([
      {name:'1. Claim',sub:'Locked',state:'done'},
      {name:'2. Cancel',sub:hasCancel?'Cancelled':'Skipped',state:hasCancel?'done':'skip'},
      {name:'3. Gateway',sub:att>1?`OK (${att} tries)`:'Committed',state:'done'},
      {name:'4. Finalize',sub:'Refunded',state:'done'},
    ],'Completed execution saga');
  }
  if(p.status==='ESCALATED'){
    const partial=p.outcome_code==='CANCELLED_REFUND_ESCALATED';
    return sagaPipeline([
      {name:'1. Claim',sub:'Locked',state:'done'},
      {name:'2. Cancel',sub:partial?'Committed':(hasCancel?'Checked':'Skipped'),state:partial?'done':(hasCancel?'warn':'skip')},
      {name:'3. Gateway',sub:att?`Failed ×${att}`:'Unconfirmed',state:'fail'},
      {name:'4. Finalize',sub:'Escalated',state:'warn'},
    ],partial?'Partial-failure saga (shipment cancelled, refund escalated)':'Escalated execution saga');
  }
  return null;
}
function sagaFromEvents(events, p){
  if(!events?.length)return null;
  const types=new Set(events.map(e=>e.event_type));
  const isApproval=events.some(e=>['PROPOSAL_CLAIMED','SHIPMENT_CANCELLED','GATEWAY_ATTEMPT','GATEWAY_RETRY','GATEWAY_COMMITTED','REFUND_RECORDED','EXECUTION_ESCALATED','APPROVAL_REPLAYED'].includes(e.event_type));
  if(!isApproval)return null;
  const hasCancel=types.has('SHIPMENT_CANCELLED')||p?.actions?.includes('CANCEL_SHIPMENT');
  const retries=events.filter(e=>e.event_type==='GATEWAY_RETRY').length;
  const gwOk=types.has('GATEWAY_COMMITTED')||types.has('REFUND_RECORDED')||p?.status==='SUCCEEDED';
  const esc=types.has('EXECUTION_ESCALATED')||p?.status==='ESCALATED';
  const replayed=types.has('APPROVAL_REPLAYED');
  if(replayed&&!types.has('PROPOSAL_CLAIMED')){
    return sagaPipeline([
      {name:'1. Lookup',sub:'Idempotency',state:'done'},
      {name:'2. Cancel',sub:'Skipped',state:'skip'},
      {name:'3. Gateway',sub:'No duplicate',state:'done'},
      {name:'4. Replay',sub:'Same receipt',state:'done'},
    ],'Idempotent replay trace (zero duplicate side effects)');
  }
  return sagaPipeline([
    {name:'1. Claim',sub:types.has('PROPOSAL_CLAIMED')?'Leased':'Checked',state:'done'},
    {name:'2. Cancel',sub:types.has('SHIPMENT_CANCELLED')?'Cancelled':(hasCancel?'Checked':'Skipped'),state:types.has('SHIPMENT_CANCELLED')?'done':(hasCancel?'warn':'skip')},
    {name:'3. Gateway',sub:gwOk?(retries?`Retry ×${retries} → OK`:'Committed'):(retries?`Failed (${retries+1} tries)`:'Unconfirmed'),state:gwOk?'done':(esc?'fail':'active')},
    {name:'4. Finalize',sub:gwOk?'Refunded':(esc?'Escalated':'In progress'),state:gwOk?'done':(esc?'warn':'active')},
  ],'Execution saga stages');
}
function proposalResult(p) {
  const result=receipts.get(p.id);
  if(p.status==='EXECUTING'){
    const box=div('block',div('loading','Processing '+p.order_id),span('sub',nice(p.execution_phase)+' · Attempt '+p.attempts),sagaForProposal(p,'receipt'));
    if(Date.now()-(approvalStarts.get(p.id)??Date.now())>=60000)box.append(write('Retry same approval',()=>operate(p.id,'resume'),'surface','refresh'));
    return box;
  }
  if(!['SUCCEEDED','ESCALATED'].includes(p.status))return null;
  const refund=state.refunds.find(r=>r.proposal_id===p.id);
  const ticket=state.escalations.find(r=>r.proposal_id===p.id);
  const failed=p.status==='ESCALATED';
  const receipt=div('block receipt '+(failed?'warn':'ok'),
    div('tagline',icon(failed?'warning':'check'),strong(failed?(p.outcome_code==='CANCELLED_REFUND_ESCALATED'?'Shipment cancelled · Refund unconfirmed':'Refund unconfirmed'):'Refund completed')),
    div('inline',mono(p.order_id),mono(nice(p.outcome_code))),
    sagaForProposal(p,'receipt'),
    div('totals',div('',span('muted','Proposed'),strong(money(p.refund_paise))),
      div('',span('muted','Settled'),strong(money(refund?.amount_paise??result?.refund_paise??(failed?0:null))))),
    line('Shipment',result?.shipment_status||order(p.order_id)?.shipment_status),
    line('Refund',result?.refund_status||(failed?'UNCONFIRMED':'COMPLETED')),
    line('Refund ID',mono(refund?.refund_id||result?.refund_id||(failed?'None':null))),
    failed?line('Escalation',mono(ticket?.escalation_id||result?.escalation_id)):line('Gateway ID',mono(refund?.gateway_txn_id||result?.gateway_txn_id)),
    line('Attempts',p.attempts),line('Idempotency key',mono(p.idempotency_key)));
  if(failed)receipt.append(fold('Escalation details',el('p','prose',ticket?.summary||result?.message||'Manual reconciliation required.')));
  if(result?.replayed)receipt.append(div('tagline',icon('check'),'Replay verified · Same operation'));
  receipt.append(write('Test Idempotent Replay',()=>operate(p.id,'replay'),'surface','refresh'));
  return receipt;
}
function review(id) {
  const p=getPending();
  if(!p||p.id!==id||p.status!=='PENDING'||!p.requires_approval)return;
  if(Date.now()>=Date.parse(p.expires_at))return toast('Proposal expired. Ask for a new proposal.');
  const body=openModal('Review & approve refund','approval');pendingOpen=id;
  const compound=p.actions.includes('CANCEL_SHIPMENT');
  const o=order(p.order_id);
  const blast=div('blast-grid',
    div('blast-cell',span('blast-lbl','Financial impact'),strong(money(p.refund_paise)),span('blast-sub',nice(p.reason))),
    div('blast-cell'+(compound?' warn-cell':''),span('blast-lbl','Shipment impact'),
      strong(compound?'Cancel shipment':'No shipment change'),
      span('blast-sub',compound?'Irreversible before payment':'Merchandise / order only')),
    div('blast-cell',span('blast-lbl','Idempotency key'),mono(p.idempotency_key),span('blast-sub','Duplicate refund protection')),
    div('blast-cell',span('blast-lbl','Frozen snapshot'),
      strong(p.chaos_mode?'Chaos ON':'Chaos OFF'),
      span('blast-sub',(o?.item_name||p.order_id).slice(0,34))));
  body.append(div('inline',mono(p.order_id),pill('PENDING'),pill(p.chaos_mode?'PENDING':'OFF','Chaos '+(p.chaos_mode?'on':'off')+' · Frozen')),
    blast,
    div('block',breakdown(p,'Proposed refund')),
    sagaForProposal(p,'preview'),
    compound?div('block warn',div('tagline',icon('warning'),strong('Irreversible compound action')),
      'The shipment cancels first and commits independently. If the payment gateway fails after retries, the cancellation stays in effect and an escalation ticket opens automatically.'):document.createDocumentFragment(),
    rules(p),line('Proposal',mono(p.id)),line('Frozen policy date',state.app_today),
    line('Proposal expires',new Date(p.expires_at).toLocaleString(undefined,{timeZoneName:'short'})));
  const chat=state.messages.find(m=>m.response?.proposal?.id===id)?.response;
  if(chat?.message.startsWith('I ignored the policy override request.')){
    body.firstElementChild.after(div('warning',icon('shield'),chat.message.split('\n')[0]));
  }
  $('dialog-actions').append(write('Reject',()=>operate(id,'reject'),'surface reject'),
    write('Confirm '+money(p.refund_paise),()=>operate(id,'approve'),'primary','check'));
}
const plain=s=>s.replace(/\*\*([^*]+)\*\*/g,'$1').replace(/`([^`]+)`/g,'$1');
function renderTurn(c){
  const p=prop(c.proposal?.id),d=c.decision;
  const box=div('answer',div('inline',icon('stars'),strong('Copilot'),pill(c.answer_type,c.answer_type==='APPROVAL_REQUIRED'?'Proposal':nice(c.answer_type))));
  box.id='turn-'+c.chat_trace_id;
  const message=c.message.replaceAll('CANCELLED_REFUND_ESCALATED',nice('CANCELLED_REFUND_ESCALATED'));
  const text=el('p','prose',plain(message));
  if(d){
    const question=state.messages.find(m=>m.role==='user'&&m.trace_id===c.chat_trace_id);
    if(presets.some(s=>s.category==='abstain'&&s.prompt===question?.content)){
      box.append(div('block warn',strong('Order context applied'),
        'The server evaluated '+d.order_id+'. Try this general policy question in a fresh sandbox.'));
    }
    if(c.message.startsWith('I ignored the policy override request.')){
      box.append(div('warning',icon('shield'),c.message.split('\n')[0]));
    }
    const summary=div('block',line(mono(d.order_id),pill(d.decision)),line('Reason',nice(d.reason_requested)));
    if(d.decision==='ELIGIBLE'){
      summary.append(breakdown(d));
      if(!p)summary.append(span('sub','Eligibility only. No refund was staged by this turn.'));
    }
    else summary.append(el('p','prose',d.summary));
    summary.append(rules(d),fold('Original response',text));box.append(summary);
  } else box.append(text);
  if(c.citations?.length)box.append(fold('Policy sources · '+c.citations.length,...c.citations.map(a=>div('source',mono(a.section_id),strong(a.title),el('p','prose',plain(a.excerpt))))));
  if(c.grounding_blocked&&!d)box.append(div('warning',icon('shield'),'Unsupported model output blocked'));
  for(const warning of c.warnings||[]){
    // Keep technical diagnostics out of chat, including earlier saved warnings.
    if(/^(Grounding guard blocked|Stopped duplicate identical tool call|Blocked \d+ unauthorized or malformed tool)/.test(warning))continue;
    box.append(el('p','sub',warning));
  }
  if(p)box.append(div('line',mono(p.id),pill(p.status)));
  const result=p&&proposalResult(p);
  if(result)box.append(result);
  const ticket=matchingTicket(c);
  if(ticket||c.escalation_id)box.append(div('block warn',strong('Human review requested'),mono(ticket?.escalation_id||c.escalation_id)));
  else if(canRequestReview(c)){
    box.append(div('block warn',strong('Human review required'),span('prose',c.proposed_escalation_topic),
      write('Confirm human review',()=>escalate(c),'surface','arrow')));
  }
  box.append(div('meta',traceButton(c),span('',modeName(c.metrics.retrieval_mode)),span('',latency(c.metrics.latency_ms))));
  return box;
}
function canRequestReview(c){
  return !draft && state.messages.at(-1)?.trace_id===c.chat_trace_id &&
    c.escalation_required && c.proposed_escalation_topic &&
    ['ABSTAIN','REVIEW_REQUIRED'].includes(c.answer_type) && !c.escalation_id && !matchingTicket(c);
}
function matchingTicket(c) {
  if(!c.escalation_required)return null;
  const oid=c.decision?.order_id??null;
  return confirmedOffers.get(c.chat_trace_id)||state.escalations.find(t=>t.order_id===oid&&
    (t.summary.trim().toLowerCase()===c.proposed_escalation_topic?.trim().toLowerCase()||
    (oid&&(t.proposal_id||t.reason_code===c.escalation_reason_code))));
}
function renderChat(bottom=false){
  const sc=$('scroll'), last=sc.scrollTop;
  const showDraft=draft&&!state.messages.some(m=>
    (draft.request_id&&m.response?.request_id===draft.request_id)||(draft.trace_id&&m.trace_id===draft.trace_id));
  $('welcome').hidden=!!state.messages.length||!!showDraft;
  const nodes=[];
  for(const m of state.messages){
    nodes.push(m.response?renderTurn(m.response):div('user',m.content));
  }
  if(showDraft)nodes.push(div('user',draft.message),div('loading',draft.status));
  $('messages').replaceChildren(...nodes);
  const p=getPending();
  $('pending').replaceChildren();
  if(p?.status==='PENDING'&&p.requires_approval){
    const expired=Date.parse(p.expires_at)<=Date.now();
    const badge=div('pending',div('',strong(expired?'Proposal expired':'Approval required'),el('small','',p.order_id+' · '+money(p.refund_paise)+' · Chaos '+(p.chaos_mode?'on':'off'))));
    if(!expired)badge.append(write('Review',()=>review(p.id),'primary','arrow'));
    $('pending').append(badge);
  }
  if(pendingOpen&&pendingOpen!==p?.id)closeModal();
  sc.scrollTop=bottom?sc.scrollHeight:last;
  // Keep the outcome and amounts visible even on short screens.
  if(bottom){
    const turn=typeof bottom==='string'?$('turn-'+bottom):$('messages').lastElementChild;
    const card=turn?.querySelector('.receipt')||turn?.querySelector('.block.warn');
    if(card)sc.scrollTop+=Math.min(0,card.getBoundingClientRect().top-sc.getBoundingClientRect().top-8);
  }
}
function render(initial=false){
  $('model').textContent=modelName(state.model);$('mode').textContent=modeName(state.retrieval_mode);
  $('date').textContent='Frozen policy date · '+new Date(state.app_today+'T12:00:00Z').toLocaleDateString('en-GB',{day:'numeric',month:'short',year:'numeric',timeZone:'UTC'});
  $('stats').replaceChildren(...[['p50',latency(metrics.p50_latency_ms)],['p95',latency(metrics.p95_latency_ms)],['Avg. cost','$'+metrics.avg_cost_usd.toFixed(5)]].map(([k,v])=>span('',k+' ',el('b','',metrics.tickets?v:'—'))));
  for(const p of state.proposals)if(p.status==='EXECUTING')startPoll(p.id,generation);
  renderLedger();renderChat(initial);controls();
}

// Transport retries preserve payload identity. A provider failure needs a new turn.
function sizeInput(){
  const field=$('prompt');
  field.style.height='auto';field.style.height=field.scrollHeight+'px';
  controls();
}
$('prompt').oninput=sizeInput;
$('prompt').onkeydown=e=>{
  if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();$('composer').requestSubmit();}
};
document.onkeydown=e=>{
  if(e.key==='/'&&!dialog.open&&!e.ctrlKey&&!e.metaKey&&!['INPUT','TEXTAREA','SELECT'].includes(e.target.tagName)){
    e.preventDefault();switchView('ledger');$('query').focus();
  }
};
$('composer').onsubmit=e=>{
  e.preventDefault();
  const message=$('prompt').value.trim();
  if(message)send({message,chaos_mode:chaos,client_message_id:crypto.randomUUID()});
};
async function recover(g){
  if(!active(g))return;
  try {await sync(g);}
  catch(err) {if(active(g)){ready=false;fail(err,g);}}
}
async function send(payload){
  if(!ready||busy||exhausted||Date.now()<cooldown)return;
  const g=generation;busy=true;clearNotice();retryPayload=null;
  if(!payload.preset_id)$('prompt').value='';
  draft={message:payload.message,status:'Checking policies and order details'};
  renderChat(true);sizeInput();
  let completed=false,uncertain=false;
  try {
    for(let attempt=0;attempt<12;attempt++){
      if(attempt){
        draft.status='Waiting for the original request';
        renderChat(true);
        await delay(Math.min(8000,1200*2**attempt),g);
      }
      let result;
      try {result=await api('chat',payload,g);}
      catch(err){
        guard(g);
        if(err.status&&![502,504].includes(err.status))throw err;
        uncertain=true;
        if(attempt>=3)throw err;
        continue;
      }
      guard(g);
      const c=result.data;
      draft.request_id=c.request_id;draft.trace_id=c.chat_trace_id;
      if(result.status===202||c.answer_type==='PROCESSING'){uncertain=true;continue;}
      completed=true;draft=null;
      if(await sync(g)) {
        renderChat(true);
        if(c.answer_type==='APPROVAL_REQUIRED'&&c.proposal?.id===getPending()?.id)review(c.proposal.id);
      }
      return;
    }
    throw new Error('The original turn is still processing.');
  } catch(err) {
    if(!active(g))return;
    const requestId=draft?.request_id;
    draft=null;
    await recover(g);if(!active(g)||!ready)return;
    if(requestId&&state.messages.some(m=>m.response?.request_id===requestId))return;
    fail(err,g);
    if(!active(g))return;
    if(uncertain&&!completed&&(!err.status||[502,504].includes(err.status))) {
      retryPayload=payload;
      notice('Result uncertain. Check the same request without sending a second turn.',()=>send(retryPayload),'Check request','retry');
    } else if(!completed&&!payload.preset_id) $('prompt').value=payload.message;
  } finally {
    if(active(g)){
      busy=false;draft=null;sizeInput();if(state)renderChat(true);
      if(!dialog.open&&matchMedia('(pointer:fine)').matches)$('prompt').focus();
    }
  }
}
async function operate(id,action){
  if(busy||!ready)return;
  const p=prop(id);
  if(!p)return;
  const replay=action==='replay', resume=action==='resume', reject=action==='reject';
  if(replay&&!['SUCCEEDED','ESCALATED'].includes(p.status))return;
  if(resume&&p.status!=='EXECUTING')return;
  if(!replay&&!resume&&(getPending()?.id!==id||p.status!=='PENDING'||!p.requires_approval))return;
  if(!replay&&!resume&&Date.parse(p.expires_at)<=Date.now()){closeModal();renderChat();return toast('Proposal expired. Request a new proposal.');}
  const g=generation;
  busy=true;clearNotice();closeModal();switchView('chat');controls();
  if(!reject&&!replay)approvalStarts.set(id,Date.now());
  $('pending').replaceChildren(div('loading',reject?'Rejecting proposal':replay?'Checking original receipt':'Executing approved actions'));
  try {
    const res=await api('proposals/'+encodeURIComponent(id)+(reject?'/reject':'/approve'),null,g);
    guard(g);
    const r=res.data;
    if(!reject&&r.status!=='EXECUTING')receipts.set(id,r);
    if(!await sync(g))return;
    if(res.status===202||r.status==='EXECUTING')startPoll(id,g);
    else if(reject)toast('Proposal rejected');
    else if(r.replayed)toast('Idempotent replay · Existing receipt returned');
    else toast(r.status==='SUCCEEDED'?'Refund completed':'Payment unconfirmed · Escalation created');
  } catch(err) {
    await recover(g);if(active(g)&&ready)fail(err,g);
  } finally {
    if(active(g)){busy=false;controls();if(state)renderChat(p.chat_trace_id||true);}
  }
}
function startPoll(id,g){
  if(polls.has(id))return;
  if(!approvalStarts.has(id))approvalStarts.set(id,Date.now());
  const token=Symbol();polls.set(id,token);
  (async()=>{
    let wait=700;
    while(active(g)&&prop(id)?.status==='EXECUTING'){
      await delay(wait,g);wait=Math.min(5000,wait*1.65);
      if(busy)continue;
      const live=await get('proposals/'+encodeURIComponent(id),g);
      guard(g);
      if(live.status!=='EXECUTING'||Date.now()-approvalStarts.get(id)>=60000){
        await sync(g);guard(g);
        if(prop(id)?.status==='EXECUTING')toast('Execution still pending. You can retry the same approval.');
        else {toast('Execution updated · '+nice(live.status));renderChat(live.chat_trace_id||true);}
        break;
      }
    }
  })().catch(async err=>{
    if(active(g)){await recover(g);if(active(g)&&ready)fail(err,g);}
  }).finally(()=>{if(polls.get(id)===token)polls.delete(id);});
}
async function escalate(c){
  if(!ready||busy||!canRequestReview(c))return;
  const g=generation;busy=true;controls();clearNotice();
  try {
    const r=(await api('escalations',{chat_trace_id:c.chat_trace_id,topic:c.proposed_escalation_topic,order_id:c.decision?.order_id??null},g)).data;
    guard(g);confirmedOffers.set(c.chat_trace_id,r);
    if(await sync(g))toast((r.replayed?'Existing ticket · ':'Review requested · ')+r.escalation_id);
  } catch(err){await recover(g);if(active(g)&&ready)fail(err,g);}
  finally {if(active(g)){busy=false;controls();if(state)renderChat(true);}}
}

// Separate request, execution and replay identities.
function traceButton(c) {
  return button('View trace',()=>trace(c),'quiet trace-btn','trace');
}
function jsonView(data){return el('pre','',JSON.stringify(data,null,2));}
function trace(c){
  const p=prop(c.proposal?.id||c.id);
  const phases=[['Chat',c.chat_trace_id],['Approval',p?.approval_trace_id||c.approval_trace_id]];
  const replay=receipts.get(p?.id);
  if(replay?.replayed&&replay.trace_id!==phases[1][1])phases.push(['Replay',replay.trace_id]);
  const body=openModal('Execution trace','trace',true), token=modalToken, g=generation;
  const tabs=div('tabs'), events=div('timeline');
  body.append(tabs,events);
  let serial=0;
  async function load(index){
    const req=++serial;
    Array.from(tabs.children).forEach((b,i)=>b.setAttribute('aria-pressed',String(i===index)));
    events.replaceChildren(div('loading','Loading trace'));
    try{
      const t=await get('traces/'+encodeURIComponent(phases[index][1]),g);
      if(!active(g)||token!==modalToken||req!==serial)return;
      const sagaNode=sagaFromEvents(t.events,p);
      events.replaceChildren(...[div('line',mono(t.trace_id),span('sub',t.events.length+' events')),sagaNode].filter(Boolean));
      for(const e of t.events){
        const d=e.details||{};
        const node=div('event',div('inline',strong(nice(e.event_type)),pill(e.status)),
          div('meta',mono(e.component),e.attempt?span('','Attempt '+e.attempt):null,span('','+'+latency(e.elapsed_ms)),span('','Took '+latency(e.duration_ms))));
        if(e.event_type==='KB_RETRIEVAL'){
          node.append(div('sub',modeName(d.effective_mode),d.fallback_used?' · Fallback: '+d.fallback_reason:''));
          const hits=d.hits||[],max=Math.max(.000001,...hits.map(h=>h.score));
          const score=n=>n==null?'—':Number(n).toFixed(4);
          for(const h of hits){
            const fill=div('fill');fill.style.width=Math.max(0,h.score/max*100)+'%';
            node.append(div('hit',line(mono(h.section_id),mono((d.effective_mode==='hybrid'?'RRF ':'Score ')+score(h.score))),div('track',fill),
              span('sub','BM25 '+score(h.bm25_score)+'  ·  Cosine '+score(h.cosine_score)),
              el('p','prose',plain(h.excerpt))));
          }
        }
        if(d.http_status)node.append(mono('HTTP '+d.http_status+' · '+(d.backoff_ms||0)+' ms backoff'));
        if(d.args){
          let input=d.args;
          if(typeof input==='string'){try{input=JSON.parse(input);}catch{/* Show the raw input. */}}
          node.append(fold('Tool inputs and output',strong('Input'),jsonView(input),strong('Output'),jsonView(d.result)));
        }
        node.append(fold('Event JSON',jsonView(e)));events.append(node);
      }
      if(!t.events.length)events.append(div('empty','No events recorded for this phase.'));
    }catch(err){
      if(active(g)&&token===modalToken&&req===serial){
        if([400,404,409,410,429,503].includes(err.status)){fail(err,g);if(active(g))await recover(g);}
        else events.replaceChildren(button('Retry trace',()=>load(index),'surface','refresh'));
      }
    }
  }
  phases.forEach(([name,id],i)=>{const b=button(name,()=>load(i),'');b.disabled=!id;tabs.append(b);});
  load(phases[1][1]?1:0);
}
let visibilitySync=false;
async function onVisible(){
  if(document.hidden||!ready||busy||visibilitySync)return;
  const g=generation;visibilitySync=true;
  try {await sync(g);}catch(err){fail(err,g);}finally{visibilitySync=false;}
}
document.addEventListener('visibilitychange',onVisible);
window.addEventListener('pageshow',e=>{if(e.persisted)onVisible();});
if(typeof navigator!=='undefined'&&'serviceWorker' in navigator&&typeof location!=='undefined'&&location.protocol==='https:')navigator.serviceWorker.register('/sw.js').catch(()=>{});
boot();

// Procedural filament artwork. Sleep when the conversation covers it.
function startArtwork(){
  const canvas=$('orb'), ctx=canvas.getContext('2d');
  if(!ctx)return;
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const tau=2*Math.PI,{sin,cos}=Math;
  ctx.scale(2,2);ctx.translate(240,112.5);
  const grad=ctx.createLinearGradient(-70,-60,68,65);
  ['#52d8ff','#6a7bff','#8e3eff','#e25eff','#c58bff'].forEach((c,i)=>grad.addColorStop(i/4,c));
  const halo=ctx.createRadialGradient(0,0,12,0,0,118);
  halo.addColorStop(0,'#6259ff0b');halo.addColorStop(.53,'#7e2eff6e');halo.addColorStop(.83,'#582dbd0a');halo.addColorStop(1,'#491dff00');
  let seed=319;
  const rand=()=>((seed=seed*16807%2147483647)/2147483647);
  const stars=Array.from({length:370},()=>[rand()*tau,rand(),rand()]);
  let last=-100,frame;
  function draw(ms){
    if(!reduced.matches)frame=requestAnimationFrame(draw);
    if(ms-last<48)return;
    last=ms;
    const t=ms*.00028;
    ctx.clearRect(-240,-113,480,226);
    ctx.globalCompositeOperation='source-over';ctx.globalAlpha=1;
    ctx.fillStyle=halo;ctx.fillRect(-130,-112,260,224);
    ctx.globalCompositeOperation='lighter';ctx.fillStyle=grad;
    for(const [a,q,s] of stars){
      const r=67+q**2*115,angle=a+t*.13;
      ctx.globalAlpha=(1-q*.9)*(.28+.25*sin(t*3+a*32));
      ctx.beginPath();ctx.arc(r*cos(angle),(r-82*q**3)*sin(angle),.25+s*.75,0,tau);ctx.fill();
    }
    ctx.strokeStyle=grad;
    for(let i=0;i<92;i++){
      const u=i/91,phase=u*tau;
      ctx.beginPath();
      for(let j=0;j<=200;j++){
        const a=tau*j/200,twist=2*a+phase+.7*sin(3*a-t);
        const r=60+14*sin(twist+t)+9*cos(a*3-.7*t+phase)+4*cos(5*a+phase-t);
        const x=r*cos(a)+11*sin(phase+a+t), y=r*sin(a)+10*cos(phase+2*a-t);
        if(!j)ctx.moveTo(x,y);else ctx.lineTo(x,y);
      }
      ctx.lineWidth=i%13===0?1.15:.62;
      ctx.globalAlpha=i%13===0?.65:.24+.08*cos(phase+t);
      ctx.stroke();
    }
  }
  function update(){
    cancelAnimationFrame(frame);
    if(!document.hidden&&!$('welcome').hidden&&$('chat').clientWidth){
      last=-100;draw(reduced.matches?0:performance.now());
    }
  }
  new MutationObserver(update).observe($('welcome'),{attributes:true,attributeFilter:['hidden']});
  new ResizeObserver(update).observe(canvas);document.addEventListener('visibilitychange',update);
  reduced.addEventListener('change',update);update();
}
startArtwork();
