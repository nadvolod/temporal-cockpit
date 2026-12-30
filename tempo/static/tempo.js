// Tempo: draws the snapshot the server streams over SSE.
const $ = id => document.getElementById(id);
const byText = key => (a, b) => a[key].localeCompare(b[key], undefined, { sensitivity: 'base' });
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const inRanges = (n, ranges) => (ranges || []).some(([a, b]) => n >= a && n <= b);

let ALL = null;   // /api/features: every Industry's catalog
let CAT = null;   // the shown Industry's catalog
let SNAP = null;  // latest snapshot
let SDK_ID = null;  // the SDK this browser shows; chosen here, never sent to the server (docs/adr/0002)
const UI = { feature: null, selected: null, follow: true, file: null, how: 'cli', shown: null, shownUntil: 0, queue: [], pop: null, tuiPath: null, tuiQuery: null };

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { 'content-type': 'application/json' }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(detailText(body.detail) || r.statusText);
  return body;
}
// FastAPI sends a string, or a list of {loc, msg} for a validation error
function detailText(d) {
  if (d == null || typeof d === 'string') return d;
  if (Array.isArray(d)) return d.map(x => (x && x.msg) ? `${(x.loc || []).slice(1).join('.') || 'request'}: ${x.msg}` : JSON.stringify(x)).join('; ');
  return JSON.stringify(d);
}
const post = (p, b) => api(p, { method: 'POST', body: JSON.stringify(b ?? {}) });
const put = (p, b) => api(p, { method: 'PUT', body: JSON.stringify(b) });

let toastT;
function toast(html) { const t = $('toast'); t.innerHTML = html; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => (t.hidden = true), 2600); }

// ---- syntax highlighting, per SDK -------------------------------------------
const SYNTAX = {
  python: /(#.*$)|("(?:[^"\\]|\\.)*")|(@[\w.]+)|\b(\d+(?:\.\d+)?)\b|\b(async|await|def|class|return|if|for|in|try|except|raise|lambda|self|None|True|False|not|and|or|with|import|from|as)\b|\b([A-Za-z_]\w*)(?=\()/g,
  java: /(\/\/.*$|\/\*.*?\*\/)|("(?:[^"\\]|\\.)*")|(@[\w.]+)|\b(\d+(?:\.\d+)?[LDF]?)\b|\b(public|private|protected|static|final|class|interface|record|enum|implements|extends|return|if|else|for|while|try|catch|finally|throw|throws|new|void|this|null|true|false|import|package|var|int|long|double|boolean|break|continue)\b|\b([A-Za-z_]\w*)(?=\()/g,
};
function hl(line, sdk = SDK_ID) {
  const out = [];
  const re = new RegExp(SYNTAX[sdk] || SYNTAX.python);
  let last = 0, m;
  while ((m = re.exec(line))) {
    out.push(esc(line.slice(last, m.index)));
    const cls = m[1] ? 't-com' : m[2] ? 't-str' : m[3] ? 't-dec' : m[4] ? 't-num' : m[5] ? 't-kw' : 't-fn';
    out.push(`<span class="${cls}">${esc(m[0])}</span>`);
    last = m.index + m[0].length;
  }
  out.push(esc(line.slice(last)));
  return out.join('');
}

// ---- knobs ----------------------------------------------------------------
const KN = () => Object.fromEntries(CAT.knobs.map(k => [k.id, k]));
function fmt(k, v) {
  if (k.unit === '%') return Math.round(v * 100) + '%';
  if (k.unit === 's') return (k.step >= 1 ? String(v) : Number(v).toFixed(1)) + 's';
  if (k.unit === '$') return '$' + v;
  if (typeof k.default === 'boolean') return v ? 'True' : 'False';
  return String(v);
}
function ghost(file, n) {
  const id = (FV(file).ghosts[file] || {})[n];
  if (!id || !SNAP) return '';
  return `<span class="ghost">← ${id} = <b>${esc(fmt(KN()[id], SNAP.settings[id]))}</b></span>`;
}
function line(file, n, cls) {
  const fv = FV(file), src = fv.files[file].split('\n')[n - 1] ?? '';
  const hang = src.length - src.trimStart().length + 4;  // wrapped rows sit one indent in from the line's own
  return `<div class="ln ${cls}"><span class="n">${n}</span><span class="src" style="padding-left:${hang}ch;text-indent:-${hang}ch">${hl(src, fv.id) || ' '}${ghost(file, n)}</span></div>`;
}
const CONTEXT = 3;  // lines shown around the code that's running, so the step reads in its place
function excerpt(file, ranges, hl) {
  const total = FV(file).files[file].split('\n').length, out = [];
  // each range with its context; windows that touch or overlap are drawn once, as one
  const wins = [];
  [...(ranges || [])].sort((x, y) => x[0] - y[0]).forEach(([a, b]) => {
    const lo = Math.max(1, a - CONTEXT), hi = Math.min(total, b + CONTEXT), last = wins[wins.length - 1];
    if (last && lo <= last.hi + 1) { last.hi = Math.max(last.hi, hi); last.core.push([a, b]); }
    else wins.push({ lo, hi, core: [[a, b]] });
  });
  wins.forEach(({ lo, hi, core }, i) => {
    if (i) out.push('<div class="ln gap"><span class="n">⋯</span></div>');
    for (let n = lo; n <= hi; n++) out.push(line(file, n, inRanges(n, hl) ? 'run' : inRanges(n, core) ? '' : 'dim'));
  });
  return out.join('');
}
function wholeFile(file, featureRanges) {
  return FV(file).files[file].split('\n').map((_, i) => line(file, i + 1, inRanges(i + 1, featureRanges) ? 'feat' : '')).join('');
}

// ---- focus with the 1.5s linger on the Teaching feature's steps ------------
const feature = () => CAT.features.find(f => f.id === UI.feature) || CAT.features[0];
const isHot = step => { const h = feature().hot_steps; return h.includes('*') || h.includes(step.key); };
// A starred step lingers 1.5s in Auto, shortened while later steps wait, so a burst of steps
// (a failed attempt and its retry) is still shown one by one without the pane falling behind.
function show(step) {
  UI.shown = step;
  UI.shownUntil = SNAP.mode === 'auto' && isHot(step) ? Date.now() + 1500 / (1 + UI.queue.length) : 0;
}
function enqueue(f) {
  const q = UI.queue, last = q[q.length - 1];
  if (last && last.seq === f.seq) return;
  if (last && !isHot(last)) q[q.length - 1] = f; else q.push(f);  // a step that isn't starred doesn't wait
  if (q.length > 8) q.shift();
}
function chooseFocus() {
  const f = SNAP.focus;
  if (!f || (UI.shown && f.seq === UI.shown.seq)) return;
  if (UI.shown && (Date.now() < UI.shownUntil || UI.queue.length)) { enqueue(f); return; }
  show(f);
}

// ---- pieces ---------------------------------------------------------------
const STATE_LABEL = { running: 'running', waiting: 'waiting', completed: 'completed', compensating: 'compensating', compensated: 'compensated', failed: 'failed', cancelled: 'cancelled' };
const ICON = { done: '✓', failed: '✕', retry: '↻', waiting: '‖', compensated: '↶', compensating: '↶', skipped: '–' };
function subStepsHTML(o) {
  const r = o.remote;
  if (!r || !r.workflow) return '';
  return `<span class="substeps"><span class="team">${esc(r.namespace)}</span>${stepperRows(r.workflow).map(s => {
    const st = r.steps[s.key] || { status: 'pending' };
    return `<span class="step ${esc(st.status)}"><span class="ic">${ICON[st.status] || '·'}</span>${esc(s.label)}</span>`;
  }).join('')}</span>`;
}
// A step that just finished gets a little pop; steps already done when the page drew don't
const DONE_SEEN = new Set();
let doneSeeded = false;
function justDone(o, key, st) {
  if (st.status !== 'done') return '';
  const k = `${o.id}:${key}`;
  if (DONE_SEEN.has(k)) return '';
  DONE_SEEN.add(k);
  return doneSeeded ? ' just' : '';
}
const shownRows = o => stepperRows(o.workflow).filter(s => o.steps[s.key] && o.steps[s.key].status !== 'skipped');
function trackHTML(o) {
  return `<span class="track" aria-hidden="true">${shownRows(o).map(s => {
    const st = o.steps[s.key];
    return `<i class="sg ${esc(st.status)}${justDone(o, s.key, st)}" title="${esc(s.label)}: ${esc(st.status)}"></i>`;
  }).join('')}</span>`;
}
function stepperHTML(o) {
  return `<div class="stepper">${shownRows(o).map((s, i) => {
    const st = o.steps[s.key];
    const att = st.attempt > 1 && ['running', 'retry', 'done', 'failed'].includes(st.status) ? ` <span class="tnum">${esc(st.attempt)}/${esc(o.settings.max_attempts)}</span>` : '';
    return `${i ? '<span class="join"></span>' : ''}<span class="step ${esc(st.status)}${justDone(o, s.key, st)}"><span class="ic">${ICON[st.status] || i + 1}</span>${esc(s.label)}${att}</span>${o.remote && o.remote.step === s.key ? subStepsHTML(o) : ''}`;
  }).join('')}</div>`;
}
// What a run is, told the way its Industry's own app would: a product, a payee, a flight
const GOODS_SVG = {
  bag: '<path d="M5 8h14l-1.2 12H6.2z"/><path d="M9 8V6.5a3 3 0 0 1 6 0V8"/>',
  keyboard: '<rect x="2.5" y="6.5" width="19" height="11" rx="2"/><path d="M6.5 10.5h.01M10 10.5h.01M14 10.5h.01M17.5 10.5h.01M8 14h8"/>',
  lamp: '<path d="M8.5 3h7l3 7h-13z"/><path d="M12 10v9"/><path d="M8 21h8"/>',
  monitor: '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M12 16v4M8 20h8"/>',
  bank: '<path d="M3 9.5 12 4l9 5.5"/><path d="M5.5 10.5v7M10 10.5v7M14 10.5v7M18.5 10.5v7"/><path d="M3 20h18"/>',
  desk: '<path d="M2.5 9h19"/><path d="M4 9v11M20 9v11"/><rect x="12.5" y="9" width="7.5" height="5.5"/><path d="M15 11.75h2.5"/><rect x="6" y="4" width="5" height="5" rx=".5"/>',
  plane: '<path d="M21 15.5 13.5 11V5.5a1.5 1.5 0 0 0-3 0V11L3 15.5V17l7.5-2.3V19L8.5 20.5V22l3.5-1 3.5 1v-1.5L13.5 19v-4.3L21 17z"/>',
};
const goodsIcon = k => `<svg viewBox="0 0 24 24" aria-hidden="true">${GOODS_SVG[k]}</svg>`;
const money = (n, cents) => '$' + Number(n).toLocaleString('en-US', cents ? { minimumFractionDigits: 2 } : {});
function goodsHTML(o, track) {
  const ind = IND().id, sum = String(o.items || '');
  const what = (thumb, title, sub, amt) => `<span class="thumb">${thumb}</span>
    <span class="what"><span class="title">${title}</span><span class="sub"><span class="id">${esc(o.id)}</span>${sub ? `<span>${sub}</span>` : ''}${track}</span></span>
    <span class="amt tnum">${amt}</span>`;
  if (ind === 'finance') {  // a bank statement line: who it's to, and the money leaving
    const payee = sum.replace(/^to /, '');
    const initials = payee.split(/\s+/).map(w => w[0]).join('').slice(0, 2).toUpperCase();
    const hue = [...payee].reduce((h, c) => (h * 31 + c.charCodeAt(0)) % 360, 7);
    return what(`<span class="avatar" style="--h:${hue}">${esc(initials)}</span>`, esc(payee), 'from checking ••4417', `−${money(o.total, true)}`);
  }
  if (ind === 'travel') {  // a boarding pass: the route, the stay, the fare
    const [route, nights] = sum.split(' · ');
    const [from, to] = (route || '').split(' → ');
    const title = to ? `<b class="iata">${esc(from)}</b><span class="flight">${goodsIcon('plane')}</span><b class="iata">${esc(to)}</b>` : esc(route);
    return what(goodsIcon('plane'), title, esc(nights || ''), money(o.total));
  }
  // a shop order: the product, and what's in the basket
  const items = sum.split(', ').filter(Boolean);
  const kind = ['keyboard', 'lamp', 'monitor', 'desk'].find(k => (items[0] || '').includes(k)) || 'bag';
  const title = items.map((x, i) => esc(i ? x : x.charAt(0).toUpperCase() + x.slice(1))).join(', ');
  const count = items.length > 1 ? `<span class="qty">${items.length}</span>` : '';
  return what(goodsIcon(kind) + count, title, '', money(o.total));
}
function orderCard(o) {
  const active = Object.values(o.steps).find(st => ['running', 'retry', 'waiting', 'failed', 'compensating'].includes(st.status));
  const running = Object.values(o.steps).find(st => st.status === 'running' && st.started_at);
  const timer = Object.values(o.steps).find(st => st.status === 'waiting' && st.until);
  const awaiting = o.awaiting && (IND().text[o.awaiting] || o.awaiting);
  const state = `<span class="state ${esc(o.status)}">${esc(o.status === 'waiting' && awaiting ? `awaiting ${awaiting}` : STATE_LABEL[o.status] || o.status)}</span>`;
  if (UI.selected !== o.id)  // one line: what it is, how far it got, what it's doing
    return `<div class="order line" data-act="select" data-o="${esc(o.id)}" role="button" tabindex="0" aria-label="Show ${esc(o.id)}">
      ${goodsHTML(o, trackHTML(o))}${o.status === 'waiting' ? signalButton(o) : ''}${cancellable(o) ? cancelButton(o) : ''}${state}</div>`;
  return `<div class="order sel" data-act="select" data-o="${esc(o.id)}">
    <header>${goodsHTML(o, '')}${cancellable(o) ? cancelButton(o) : ''}${state}</header>
    ${stepperHTML(o)}
    ${timer ? `<div class="bar timer"><i data-start="${timer.started_at}" data-until="${timer.until}"></i></div><div class="note" data-until="${timer.until}">${esc(timer.note)}</div>` : ''}
    ${o.status === 'waiting' ? `<div class="cta"><span><b>Waiting for a human.</b> This Workflow is parked on <code>${esc(W().wait)}</code> until it receives a Signal.</span>${signalButton(o)}</div>` : ''}
    ${running ? `<div class="bar"><i data-start="${running.started_at}"></i></div>` : ''}
    ${active && active.note && active.status !== 'waiting' && !timer ? `<div class="note ${active.status === 'failed' ? 'bad' : ''}">${esc(active.note)}</div>` : ''}
  </div>`;
}
// The Heartbeats Lesson: the customer may cancel a run that is still going
const cancellable = o => feature().actions.includes('cancel_order') && o.kind !== 'activity' && o.status === 'running';
const cancelButton = o => `<button type="button" class="btn cancel" data-act="cancel" data-o="${esc(o.id)}">${esc(IND().text.cancel || 'Cancel')}</button>`;
const SIGNALS = { approval: ['approve', 'approve'], correction: ['correct', 'correct'] };  // awaiting -> [action, word]
function signalButton(o, suffix = '') {
  const [act, word] = SIGNALS[o.awaiting] || SIGNALS.approval;
  return `<button type="button" class="btn signal" data-act="${act}" data-o="${esc(o.id)}">Send ${esc(W()[word])} Signal${suffix}</button>`;
}
function modeHTML() {
  const n = SNAP.next || {}, why = n.reason ? esc(n.reason) : '';
  const label = { step: 'Step', auto: 'Auto', slow: 'Slow' };
  const cloud = onCloud();  // Temporal Cloud runs in Auto: Tempo's proxy only paces the Dev server
  return `<span class="modes" role="group" aria-label="Run mode" ${why ? `title="${why}"` : ''}>${['step', 'auto', 'slow'].map(v =>
    `<button type="button" data-act="mode" data-v="${v}" aria-pressed="${SNAP.mode === v}" ${cloud && v !== 'auto' ? `disabled title="${esc(DEV_ONLY)}"` : v === 'slow' ? 'title="Slow motion: one step every 5s"' : ''}>${label[v]}${v === 'slow' && SNAP.mode === 'slow' ? '<span class="holdshort tnum"></span>' : ''}</button>`).join('')}</span>
    ${SNAP.mode === 'step' ? `<button type="button" class="btn primary sm next ${n.ready ? 'ready' : ''}" data-act="next" ${n.ready ? '' : 'disabled'} title="${why || 'Shortcut: → or N'}">Next ›</button>` : ''}`;
}
function workerRow(id, name, up, label = name) {
  const team = id === 'main' ? '' : ` data-team="${esc(id)}"`;
  return up
    ? `<button type="button" class="wchip up" data-act="worker" data-v="kill"${team} title="${esc(name)} is running. Click to kill it."><span class="dot"></span><span class="wname">${esc(label)}</span><span class="wact">Kill ${esc(label)}</span></button>`
    : `<button type="button" class="wchip down" data-act="worker" data-v="restart"${team} title="${esc(name)} is stopped. Click to restart it."><span class="dot"></span>${esc(label)} stopped · <b>Restart</b></button>`;
}
// The Worker process's CPU and RAM, and the Workflow cache it started with
function usageHTML() {
  const u = SNAP.worker_usage, n = x => Number(x).toLocaleString();
  const want = SNAP.settings.workflow_cache_size, has = SNAP.worker_cache;
  const cache = has == null ? '' : `<span>cache <b>${n(has)}</b>${want !== has ? ` <span class="pending">→ ${n(want)} on Restart</span>` : ''}</span>`;
  return `<span class="usage tnum" title="The Worker process, sampled once a second">
    <span>CPU <b>${u ? `${u.cpu.toFixed(1)}%` : '—'}</b></span><span>RAM <b>${u ? `${n(u.rss_mb.toFixed(0))} MB` : '—'}</b></span>${cache}</span>`;
}
// The Timers Lesson: the latest bulk run's Worker usage while its API calls were open, beside its Timers
const timersLesson = () => feature().actions.includes('place_timer_order');
function phasesHTML() {
  const p = SNAP.phases || {}, a = p.activities, t = p.timers, n = x => Number(x).toLocaleString();
  const cell = (x, f) => `<td>${x ? f(x) : '—'}</td>`;
  const row = (name, f, hint = '') => `<tr><th scope="row"${hint ? ` title="${esc(hint)}"` : ''}>${name}</th>${cell(a, f)}${cell(t, f)}</tr>`;
  const counted = x => 'slots' in x;
  const slots = (a && a.slots) || (t && t.slots);
  const want = SNAP.settings.workflow_cache_size, has = SNAP.worker_cache;
  const cache = has == null ? '' : `<div class="pmeta tnum">Workflow cache <b>${n(has)}</b>${want !== has ? ` <span class="pending">→ ${n(want)} on Restart</span>` : ''}</div>`;
  const empty = !a && !t ? `<div class="pmeta">${SNAP.phases ? 'Measuring…' : `Place 1,000 ${esc(IND().plural)} to compare.`}</div>` : '';
  return `<div class="phases"><table class="ptable tnum">
    <thead><tr><th></th><th scope="col">API calls</th><th scope="col">Timers</th></tr></thead>
    <tbody>${row('CPU avg', x => `${x.cpu.toFixed(1)}%`)}
    ${row('RAM peak', x => `${n(x.rss_mb.toFixed(0))} MB`)}
    ${row('Activities', x => counted(x) ? n(x.activities) : '—', 'Activities running on the Worker, at most')}
    ${row(`Free slots${slots ? ` <span class="pmeta">of ${n(slots)}</span>` : ''}`, x => counted(x) ? n(x.slots_free) : '—', 'Activity slots free, at fewest')}
    ${row('In memory', x => counted(x) ? n(x.cached) : '—', "Workflows in the Worker's cache, at most")}
    ${row('Sampled', x => `${n(x.seconds)}s`)}</tbody></table>${empty}${cache}</div>`;
}
function workerHTML() {
  const team = feature().team, w = SNAP.workers || {}, out = feature().outside;
  if (out && onCloud()) return workerRow('cloud', 'Temporal Cloud Workers', !!w.cloud, 'Cloud Workers');
  if (out) return workerRow('main', `${IND().plural} Worker`, SNAP.worker_running, IND().plural)
    + workerRow(team.id, `${team.label} Worker`, !!w[team.id], team.label) + workerRow(out.id, `${out.label} Worker`, !!w[out.id], out.label);
  // Two Workers: the chips show only the team names, so the dock stays one row
  const rows = team ? workerRow('main', `${IND().plural} Worker`, SNAP.worker_running, IND().plural) + workerRow(team.id, `${team.label} Worker`, !!w[team.id], team.label)
    : workerRow('main', 'Worker', SNAP.worker_running);
  return `${rows}<button type="button" class="ibtn" data-act="pop" data-v="worker" aria-expanded="${UI.pop === 'worker'}"
    aria-label="Worker usage" title="The Worker's CPU, RAM and Workflow cache">${ICON_SVG.usage}</button>`;
}
// Inside the Worker popover: the numbers, or the Timers Lesson's table
const workerUsageHTML = () => `<h3>Worker usage</h3>${timersLesson() ? phasesHTML() : usageHTML()}`;
function knobsHTML() {
  const hot = feature().knobs;
  return `<div class="knobs">${CAT.knobs.map(k => {
    const v = SNAP.settings[k.id];
    if (typeof k.default === 'boolean') return `<div class="knob ${hot.includes(k.id) ? 'hot' : ''}"><label class="switch" for="k-${k.id}"><span class="top" style="flex:1">${esc(k.label)}</span><input type="checkbox" id="k-${k.id}" data-knob="${k.id}" ${v ? 'checked' : ''}></label></div>`;
    return `<div class="knob ${hot.includes(k.id) ? 'hot' : ''}"><div class="top"><label for="k-${k.id}">${esc(k.label)}</label><output data-out="${k.id}">${fmt(k, v)}</output></div>
      <input type="range" id="k-${k.id}" data-knob="${k.id}" min="${k.min}" max="${k.max}" step="${k.step}" value="${v}"></div>`;
  }).join('')}</div>`;
}
// The Search Attributes Lesson: ask Visibility for runs by their Search Attributes.
// Its own container, drawn again only when the Lesson or Industry changes, so typing survives each render.
function findHTML() {
  if (!feature().actions.includes('find_runs')) return '';
  const finds = IND().finds || [];
  return `<form class="find" data-act="find-form"><label for="findq">Find ${esc(IND().plural)} with a Visibility query</label>
    <div class="find-row"><input id="findq" class="mono" spellcheck="false" autocomplete="off" value="${esc(finds[0] || '')}">
    <button type="submit" class="btn primary sm">Find</button></div>
    <div class="find-eg">${finds.map(q => `<button type="button" class="chip mono" data-act="find-eg" data-v="${esc(q)}">${esc(q)}</button>`).join('')}</div></form>`;
}
function actionsHTML() {
  const waiting = what => SNAP.orders.find(o => o.status === 'waiting' && o.awaiting === what);
  const w = waiting('approval'), c = waiting('correction');
  const pick = selected(), sel = pick && pick.kind !== 'activity' ? pick : null;  // a Standalone Activity has no Workflow to ask
  const fix = feature().actions.includes('retry_with_correction');
  const none = `(no ${IND().noun} waiting)`;
  return `${fix ? (c ? signalButton(c, ` → ${esc(c.id)}`) : `<button type="button" class="btn" disabled>Send ${esc(W().correct)} Signal ${none}</button>`)
    : w ? signalButton(w, ` → ${esc(w.id)}`) : `<button type="button" class="btn" disabled>Send ${esc(W().approve)} Signal ${none}</button>`}
    <button type="button" class="btn" data-act="query" ${sel ? '' : 'disabled'}>Query ${esc(W().query)}${sel ? ` → ${esc(sel.id)}` : ''}</button>
    <button type="button" class="btn" data-act="update" ${sel ? '' : 'disabled'}>Update ${esc(W().update)}${sel ? ` → ${esc(sel.id)}` : ''}</button>`;
}
const selected = () => SNAP.orders.find(o => o.id === UI.selected) || SNAP.orders[0];
const IND = () => CAT.industry;  // the shown Industry: its nouns and wording
// the shown SDK's view of this Industry: its files, tab labels, highlights and code words
const SV = () => ({ id: SDK_ID, ...(CAT.sdks[SDK_ID] || CAT.sdks[ALL.default_sdk]) });
const PV = () => ({ id: ALL.default_sdk, ...CAT.sdks[ALL.default_sdk] });
// A file the shown SDK doesn't translate yet comes from Python (docs/adr/0002)
const FV = file => (file in SV().files ? SV() : PV());
const untranslated = file => !(file in SV().files);
const W = () => SV().words;
const featureHighlight = () => ({ ...PV().features[feature().id].highlight, ...SV().features[feature().id].highlight });
const stepView = step => (step.sdks && step.sdks[SDK_ID]) || step;
const label = key => FV(key).labels[key] || key;
const featureFiles = () => feature().files || CAT.file_order;
const stepperRows = wf => (CAT.steppers && CAT.steppers[wf]) || CAT.stepper;

// ---- shell and render -----------------------------------------------------
// How to send the last Query, Signal or Update yourself: the CLI, or the Temporal UI.
function manualHTML(m) {
  if (!m) return '';
  const copy = v => `<button type="button" class="btn sm" data-act="copy" data-v="${esc(v)}">Copy</button>`;
  const tab = (v, text) => `<button type="button" data-act="how" data-v="${v}" aria-pressed="${UI.how === v}">${text}</button>`;
  const href = m.query ? `${SNAP.temporal_ui}/namespaces/default/workflows?query=${encodeURIComponent(m.query)}`
    : `${SNAP.temporal_ui}/namespaces/default/workflows/${encodeURIComponent(m.workflow_id)}`;
  const body = UI.how === 'cli'
    ? `<div class="cli-row"><code>${esc(m.cli)}</code>${copy(m.cli)}</div>`
    : `<div class="ui-where"><a href="${esc(href)}" target="_blank" rel="noopener">${esc(m.query ? 'Workflows' : m.workflow_id)} ↗</a> › ${esc(m.query ? m.where.replace(/^Workflows › /, '') : m.where)}</div>
       ${m.fields.map(([k, v]) => `<div class="cli-row"><span class="fname">${esc(k)}</span><code>${esc(v)}</code>${copy(v)}</div>`).join('')}`;
  return `<div class="cli"><div class="modes">${tab('cli', 'CLI')}${tab('ui', 'Temporal UI')}</div>${body}</div>`;
}
// The Lesson's main way to start a run is one button; the others wait in its menu
function placeHTML() {
  const t = IND().text;
  if (feature().outside) return accessPlaceHTML();
  // 1,000 runs can't be stepped one by one, so outside Auto the item says it switches to Auto first
  const bulk = role => ['bulk', role, `Place 1,000 ${IND().plural}`, SNAP.mode === 'auto' ? '' : 'switches Execution to Auto first'];
  const items = feature().actions.includes('place_resumable_order') ? [['place', 'place_resumable_order', t.place_resumable]]
    : feature().actions.includes('place_heartbeat_order') ? [['place', 'place_heartbeat_order', t.place_heartbeat]]
    : feature().actions.includes('place_nexus_order') ? [['place', 'place_nexus_order', t.place_nexus]]
    : feature().actions.includes('place_timer_order') ? [['place', 'place_timer_order', t.place_timer], bulk('timer')]
    : feature().actions.includes('place_standalone') ? [['place', 'place_standalone', t.place_standalone]]
    : feature().actions.includes('place_search_order') ? [['place', 'place_search_order', `Place ${IND().noun}`], bulk('search')]
    : [['place', 'place_order', `Place ${IND().noun}`],
       ['place', 'place_large_order', t.place_large.replace('{amount}', SNAP.settings.approval_threshold + Number(t.large_extra)), `waits for ${t.approval || 'approval'}`],
       bulk('main')];
  const [[act, v, text], ...more] = items;
  const main = `<button type="button" class="btn primary" data-act="${act}" data-v="${v}">${esc(text)}</button>`;
  if (!more.length) return main;
  return `<span class="split-btn">${main}<button type="button" class="btn primary more" data-act="pop" data-v="place" aria-label="More ways to start" title="More ways to start">▾</button></span>
    <div class="pop menu" id="pop-place" hidden>${more.map(([a, val, label, hint]) =>
      `<button type="button" class="mitem" data-act="${a}" data-v="${val}">${esc(label)}${hint ? `<small>${esc(hint)}</small>` : ''}</button>`).join('')}</div>`;
}
// ---- the Nexus access Lesson (docs/adr/0003) ---------------------------------
const DEV_ONLY = 'On Temporal Cloud this Lesson runs in Auto: Step and Slow motion work on the Dev server only.';
const NO_ALLOWLIST = 'Dev server: Endpoints have no allowlist. Any Namespace can call.';
const ACC = () => SNAP.access || { service: 'dev', cloud: { available: false, missing: [] } };
const onCloud = () => ACC().service === 'cloud';
// A team's Namespace on the shown Temporal Service: "orders", "partner" or "outside"
function nsOf(role) {
  const c = ACC().cloud.namespaces;
  if (onCloud() && c) return c[role];
  return { orders: 'default', partner: feature().team.namespace, outside: feature().outside.namespace }[role];
}
function accessPlaceHTML() {
  const t = IND().text, out = feature().outside, a = ACC(), busy = !!a.applying;
  const why = onCloud() ? (busy ? a.applying : '') : NO_ALLOWLIST;
  const btn = (act, v, text, cls = '', off = '') => `<button type="button" class="btn ${cls}" data-act="${act}" data-v="${v}" ${off ? `disabled title="${esc(off)}"` : ''}>${esc(text)}</button>`;
  return `<span class="beats">${btn('place', 'place_nexus_order', t.place_nexus, 'primary', busy ? a.applying : '')}
    ${btn('place', 'call_from_outside', t.call_outside, '', busy ? a.applying : '')}
    ${btn('access', 'allow_outside', busy && /Adding/.test(a.applying) ? 'Applying…' : t.allow_outside, '', why)}
    ${btn('access', 'reset_allowlist', busy && /Resetting/.test(a.applying) ? 'Applying…' : 'Reset allowlist', 'ghost', why)}</span>`;
}
function serviceHTML() {
  const a = ACC(), c = a.cloud, missing = (c.missing || []).join(', ');
  const tab = (v, text, off) => `<button type="button" data-act="service" data-v="${v}" aria-pressed="${a.service === v}" ${off ? `disabled title="${esc(off)}"` : ''}>${text}</button>`;
  return `<div class="svc-row"><span class="label">Temporal Service</span><span class="modes" role="group" aria-label="Temporal Service">
      ${tab('dev', 'Dev server')}${tab('cloud', 'Temporal Cloud', c.available ? (a.applying || '') : `Not configured: missing ${missing}. See the README.`)}</span>
    ${a.applying ? `<span class="applying">${esc(a.applying)}</span>` : !c.available ? `<span class="svc-note" title="Temporal Cloud needs ${esc(missing)}">Cloud not configured</span>` : ''}
    <button type="button" class="linkish" data-act="pop" data-v="compare" aria-expanded="${UI.pop === 'compare'}">Dev server vs Temporal Cloud</button></div>
    ${a.error ? `<div class="svc-note bad">${esc(a.error)}</div>` : ''}`;
}
function endpointHTML() {
  const e = ACC().endpoint, cloud = onCloud(), out = feature().outside, ind = IND();
  if (!e) return `<div class="endpoint"><div class="ep-head"><span class="label">Endpoint</span><b class="mono">${esc(feature().team.endpoint)}</b></div><div class="svc-note">Not created yet.</div></div>`;
  const who = { [nsOf('orders')]: ind.plural, [nsOf('outside')]: out.label };
  const allow = e.allowlist == null ? '<i>none: any Namespace can call</i>'
    : e.allowlist.length ? e.allowlist.map(n => `<span class="nschip mono">${esc(n)}${who[n] ? ` <small>${esc(who[n])}</small>` : ''}</span>`).join('') : '<i>empty: nobody can call</i>';
  const project = cloud ? (e.project ? `<span class="mono">${esc(e.project)}</span> <small>manages it; doesn't limit who calls</small>` : '<i>not reported by this Cloud Ops API version</i>')
    : '<i>none: the Registry is cluster-wide</i>';
  return `<div class="endpoint"><div class="ep-head"><span class="label">Endpoint</span><b class="mono">${esc(e.name)}</b>
      <span class="svc">→ <span class="mono">${esc(e.target_namespace)}</span> · <span class="mono">${esc(e.task_queue)}</span></span></div>
    <dl><dt>Allowlist</dt><dd>${allow}</dd>
    <dt>Name</dt><dd>unique ${cloud ? 'across the whole Account' : 'on this Temporal Service'}</dd>
    <dt>Project</dt><dd>${project}</dd></dl></div>`;
}
const COMPARE = [
  ['Who may call an Endpoint', 'Any Namespace', 'Only Namespaces on its allowlist'],
  ['Traffic between Namespaces', 'Plain gRPC on localhost', 'mTLS, across cells and regions: start, cancel and callbacks'],
  ['Endpoint names are unique', 'On this Temporal Service', 'Across the whole Account'],
  ['Who manages an Endpoint', 'Anyone who can reach the server', 'Its Project, with Namespace Admin on the target'],
  ['Workers sign in with', 'Nothing', 'An API key or mTLS, per Namespace'],
];
function compareHTML() {
  const col = onCloud() ? 2 : 1;
  return `<h3>Dev server vs Temporal Cloud</h3><table class="ptable compare"><thead><tr><th></th><th scope="col"${col === 1 ? ' class="on"' : ''}>Dev server</th><th scope="col"${col === 2 ? ' class="on"' : ''}>Temporal Cloud</th></tr></thead>
    <tbody>${COMPARE.map(([k, d, c]) => `<tr><th scope="row">${esc(k)}</th><td${col === 1 ? ' class="on"' : ''}>${esc(d)}</td><td${col === 2 ? ' class="on"' : ''}>${esc(c)}</td></tr>`).join('')}</tbody></table>
    <div class="svc-note">Self-hosted Temporal can add TLS and a custom Authorizer itself. Payloads are a separate matter: the Data Converter encrypts them on every Service.</div>`;
}
function accessHTML() {
  if (!feature().outside) return '';
  return `<div class="access">${serviceHTML()}${endpointHTML()}</div>`;
}
function bulkHTML() {
  const b = SNAP.bulk;
  if (!b) return '';
  const n = x => x.toLocaleString(), pct = x => (100 * x / b.total).toFixed(2) + '%';
  const done = b.started === b.total && b.completed + b.failed >= b.started;
  return `<div class="bulk"><div class="bulk-top"><span class="mono">${esc(b.prefix)}*</span>
      <span class="tnum">${done ? 'all done' : b.started < b.total ? `starting ${n(b.started)} / ${n(b.total)}` : `${n(b.running)} running`}</span></div>
    <div class="bulk-bar"><i class="ok" style="width:${pct(b.completed)}"></i><i class="bad" style="width:${pct(b.failed)}"></i><i class="run" style="width:${pct(b.running)}"></i></div>
    <div class="bulk-top tnum"><span>${n(b.completed)} completed${b.failed ? ` · ${n(b.failed)} failed` : ''}</span><span>${n(b.started)} started</span></div></div>`;
}
function renderShell() {
  UI.tuiPath = null;  // the shell is new, so is its frame
  queryDrawn = false;
  $('root').innerHTML = `<div class="tempo split">
    <section class="tui-pane" aria-label="Temporal UI">
      <iframe id="tui" title="Temporal UI" hidden></iframe>
      <div class="tui-off empty" id="tui-off" hidden></div>
    </section>
    <div class="work">
      <section class="pane codepane" id="code"></section>
      <section class="pane opane">
        <div class="ph"><span class="label" id="pane-title"></span><span class="row place" id="place"></span></div>
        <div id="access"></div>
        <div id="bulk"></div>
        <div class="olist" id="orders"></div>
      </section>
      <nav class="dock" aria-label="Controls">
        <button type="button" class="ibtn" data-act="home" aria-label="Home" title="Back to the start screen">${ICON_SVG.home}</button>
        <button type="button" class="btn sm lesson" data-act="pop" data-v="lesson" id="lesson-btn" title="Teaching, Industry and SDK"></button>
        <span class="dgrp" id="mode"></span>
        <span class="dgrp" id="worker"></span>
        <span class="dgrp dend">
          <a class="ibtn" id="tlink" target="_blank" rel="noopener" aria-label="Open the Temporal UI in a new tab" title="Open the Temporal UI in a new tab">${ICON_SVG.external}</a>
          <button type="button" class="ibtn" data-act="pop" data-v="actions" aria-label="Actions" title="Signal, Query and Update">${ICON_SVG.actions}</button>
          <button type="button" class="ibtn" data-act="pop" data-v="settings" aria-label="Settings" title="Settings">${ICON_SVG.settings}</button></span>
        <div class="pop left" id="pop-lesson" hidden>
          <div class="pfield"><label class="label" for="feature">Teaching</label>
            <select id="feature" class="fsel" data-act="feature">${[...CAT.features].sort(byText('title')).map(f => `<option value="${esc(f.id)}">${esc(f.title)}</option>`).join('')}</select></div>
          <div class="pfield"><label class="label" for="industry">Industry</label>
            <select id="industry" class="fsel">${[...ALL.industries].sort(byText('label')).map(i => `<option value="${esc(i.id)}">${esc(i.label)}</option>`).join('')}</select></div>
          <div class="pfield"><label class="label" for="sdk">SDK</label>
            <select id="sdk" class="fsel">${ALL.sdks.map(s => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join('')}</select></div>
        </div>
        <div class="pop" id="pop-worker" hidden></div>
        <div class="pop" id="pop-actions" hidden><h3>Actions on ${esc(IND().plural)}</h3><div id="find"></div><div class="row" id="actions"></div><div id="query"></div></div>
        <div class="pop wide" id="pop-settings" hidden><h3>Settings</h3><div id="knobs"></div></div>
        <div class="pop wide" id="pop-compare" hidden></div>
      </nav>
    </div>
  </div>`;
  $('feature').value = UI.feature;
  $('industry').value = CAT.industry.id;
  $('sdk').value = SDK_ID;
  setPop(UI.pop);
}
// One dock popover open at a time; its button says so
function setPop(id) {
  UI.pop = id && $(`pop-${id}`) ? id : null;
  document.querySelectorAll('.tempo .pop').forEach(p => (p.hidden = p.id !== `pop-${UI.pop}`));
  document.querySelectorAll('.tempo [data-act="pop"]').forEach(b => b.setAttribute('aria-expanded', String(b.dataset.v === UI.pop)));
}
// Small line icons for the dock, drawn in the text's colour
const ICON_SVG = Object.fromEntries(Object.entries({
  home: '<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/><path d="M10 21v-6h4v6"/>',
  external: '<path d="M14 4h6v6"/><path d="M20 4 11 13"/><path d="M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/>',
  actions: '<path d="M13 2 4 14h7l-1 8 9-12h-7z"/>',
  settings: '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/>',
  usage: '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
}).map(([k, d]) => [k, `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`]));
// The Temporal UI shows the selected run; it only moves when the selection does, so you can browse it meanwhile
function renderTui(o) {
  if (o && o.service === 'cloud') {  // the pass-through only serves the Dev server's UI
    $('tlink').href = `https://cloud.temporal.io/namespaces/${encodeURIComponent(o.namespace)}/workflows/${encodeURIComponent(o.id)}`;
    $('tui').hidden = true; $('tui-off').hidden = false; UI.tuiPath = null;
    $('tui-off').textContent = `${o.id} runs on Temporal Cloud. Open it in the Cloud UI with the ↗ button in the dock.`;
    return;
  }
  const base = SNAP.temporal_ui_embed_port ? `${location.protocol}//${location.hostname}:${SNAP.temporal_ui_embed_port}` : null;
  // after a search, the UI shows the Workflows it matched until you pick or place a run
  const path = UI.tuiQuery ? `/namespaces/default/workflows?query=${encodeURIComponent(UI.tuiQuery)}`
    : o && o.kind === 'activity' ? `/namespaces/default/activities/${encodeURIComponent(o.id)}/${encodeURIComponent(o.run_id || '')}`
    : o ? `/namespaces/${encodeURIComponent(o.namespace || 'default')}/workflows/${encodeURIComponent(o.id)}` : '/namespaces/default/workflows';
  const tl = $('tlink');
  tl.href = SNAP.temporal_ui + path;
  $('tui').hidden = !base;
  $('tui-off').hidden = !!base;
  if (!base) { $('tui-off').textContent = 'The Temporal UI can\'t be shown here. Open it in a new tab with the ↗ button in the dock.'; return; }
  // through the pass-through's start page, which opens the UI with its own sidebar folded away
  if (UI.tuiPath !== base + path) { UI.tuiPath = base + path; tuiSetAt = Date.now(); $('tui').src = `${base}/__tempo/start?to=${encodeURIComponent(path)}`; }
}
// The Temporal UI takes the keyboard when it loads. Unless you're pointing at it, give the keyboard back,
// so → / N still steps and Escape still closes a popover.
let tuiSetAt = 0, overTui = false;
document.addEventListener('mouseover', e => (overTui = e.target.id === 'tui'));
function giveKeyboardBack() {
  const f = $('tui');
  if (f && document.activeElement === f && !overTui && Date.now() - tuiSetAt < 5000) { f.blur(); window.focus(); }
}
let renderedKnobs = false;
// Replacing unchanged HTML would swap a button out from under a click, so skip it.
const lastHTML = new WeakMap();
function setHTML(el, html) {
  if (lastHTML.get(el) === html) return false;
  el.innerHTML = html;
  lastHTML.set(el, html);
  return true;
}
// The server says which Industry is shown; swap to its catalog and redraw everything.
function useIndustry(id) {
  if (CAT && CAT.industry.id === id) return;
  CAT = ALL.catalogs[id] || ALL.catalogs[ALL.default];
  if (!CAT.features.some(f => f.id === UI.feature)) UI.feature = CAT.features[0].id;
  UI.file = null; UI.shown = null; UI.queue = []; UI.selected = null; lastCodeKey = null; renderedKnobs = false;
  const url = new URL(location.href);
  url.searchParams.set('industry', CAT.industry.id);
  history.replaceState(null, '', url);
  renderShell();
}
// Each browser picks its own SDK; switching only redraws, so runs stay on the board.
function useSdk(id) {
  SDK_ID = ALL.sdks.some(s => s.id === id) ? id : ALL.default_sdk;
  try { localStorage.setItem('tempo-sdk', SDK_ID); } catch (err) {}
  const url = new URL(location.href);
  if (SDK_ID === ALL.default_sdk) url.searchParams.delete('sdk'); else url.searchParams.set('sdk', SDK_ID);
  history.replaceState(null, '', url);
  if ($('sdk')) $('sdk').value = SDK_ID;
  lastCodeKey = null;
  if (!LANDING) render();
}
let queryDrawn = false;  // the first drawing shows an old answer; only a new one opens the popover
function render() {
  if (!SNAP) return;
  $('notice').hidden = SNAP.temporal_ok;
  const o = selected();
  if (o && !UI.selected) UI.selected = o.id;
  renderTui(o);
  $('lesson-btn').innerHTML = `<b>${esc(feature().title)}</b><span class="lsub">${esc(IND().label)} · ${esc(SV().label)}</span><span aria-hidden="true">▴</span>`;
  const appIcon = { finance: 'bank', travel: 'plane' }[IND().id] || 'bag';
  $('orders').closest('.opane').className = `pane opane ind-${IND().id}`;
  setHTML($('pane-title'), `<span class="appmark">${goodsIcon(appIcon)}</span>${esc(IND().pane)}`);
  setHTML($('place'), placeHTML());
  setHTML($('find'), findHTML());
  setHTML($('access'), accessHTML());
  setHTML($('pop-compare'), feature().outside ? compareHTML() : '');
  setHTML($('bulk'), bulkHTML());
  setHTML($('orders'), SNAP.orders.length ? SNAP.orders.map(orderCard).join('') : `<div class="empty">No ${esc(IND().plural)} yet. Place one to start a Workflow.</div>`);
  doneSeeded = true;
  setHTML($('mode'), modeHTML());
  setHTML($('worker'), workerHTML());
  setHTML($('pop-worker'), workerUsageHTML());
  if (!renderedKnobs) { $('knobs').innerHTML = knobsHTML(); renderedKnobs = true; } else syncKnobs();
  setHTML($('actions'), actionsHTML());
  // a new Query answer, or how to send one yourself, opens the Actions popover so it's seen
  if (setHTML($('query'), (SNAP.query ? `<div class="queryout">${esc(SNAP.query)}</div>` : '') + manualHTML(SNAP.manual))
      && queryDrawn && (SNAP.query || SNAP.manual)) setPop('actions');
  queryDrawn = true;
  setPop(UI.pop);  // a redrawn menu comes back as it was
  renderCode();
}
function syncKnobs() {
  for (const k of CAT.knobs) {
    const el = $(`k-${k.id}`);
    if (!el || document.activeElement === el) continue;
    if (el.type === 'checkbox') el.checked = !!SNAP.settings[k.id]; else el.value = SNAP.settings[k.id];
    const out = document.querySelector(`[data-out="${k.id}"]`);
    if (out) out.textContent = fmt(k, SNAP.settings[k.id]);
  }
  document.querySelectorAll('.knob').forEach((el, i) => el.classList.toggle('hot', feature().knobs.includes(CAT.knobs[i].id)));
}
function boundaryHTML(step) {
  const team = feature().team;
  if (!team) return '';
  if (feature().outside) {
    const remote = step && step.team === team.id, out = feature().outside;
    const caller = step && SNAP.orders.find(o => o.id === step.order_id);
    const fromOutside = caller && caller.namespace === nsOf('outside');
    return `<div class="boundary"><span class="side ${!remote && !fromOutside ? 'on' : ''}">${esc(IND().plural)} · ${esc(nsOf('orders'))}</span>
      <span class="side ${!remote && fromOutside ? 'on' : ''}">${esc(out.label)} · ${esc(nsOf('outside'))}</span>
      <span class="arrow">⟶ Endpoint <b>${esc(team.endpoint)}</b> ⟶</span>
      <span class="side ${remote ? 'on' : ''}">${esc(team.label)} · ${esc(nsOf('partner'))}</span>
      <span class="wire ${onCloud() ? 'secure' : ''}">${onCloud() ? 'mTLS, across cells and regions' : 'plain gRPC on localhost'}</span></div>`;
  }
  const remote = step && step.team === team.id;
  return `<div class="boundary"><span class="side ${remote ? '' : 'on'}">${esc(IND().plural)} · default</span>
    <span class="arrow">⟶ Endpoint <b>${esc(team.endpoint)}</b> ⟶</span>
    <span class="side ${remote ? 'on' : ''}">${esc(team.label)} · ${esc(team.namespace)}</span></div>`;
}
let lastCodeKey = null;
function renderCode() {
  const pane = $('code');
  const prevPre = pane.querySelector('pre'), prev = prevPre ? prevPre.scrollTop : 0;
  const step = UI.shown;
  const following = UI.follow && step && !UI.file;
  const tabs = featureFiles().map(f => `<button type="button" class="ftab" data-act="file" data-v="${esc(f)}" aria-pressed="${!following && (UI.file || featureFiles()[0]) === f}">${esc(label(f))}</button>`).join('');
  const followBox = `<span class="cstatus"><span class="holdtxt"></span><label title="Following execution. Untick, or pick a file tab, to browse the whole file."><input type="checkbox" id="follow" data-act="follow" ${UI.follow ? 'checked' : ''}> follow</label></span>`;
  let body, key;
  if (following) {
    // One header per excerpt: the file and function, and on the running one, what is happening now
    const view = stepView(step), on = view.excerpts.find(x => x.active) || view.excerpts[0];
    body = view.excerpts.map(x => `<div class="sec ${x.active ? 'on' : ''}"><div class="sh2"><span>${esc(label(x.file))}</span><span>${esc(x.who)}</span>${x === on ? `<span class="now"><span class="dot"></span>${esc(view.label)}</span>` : ''}</div>${excerpt(x.file, x.ranges, x.active ? x.highlight : [])}</div>`).join('');
    key = 'step:' + step.seq + ':' + SDK_ID;
  } else {
    const fh = featureHighlight();
    const file = UI.file && featureFiles().includes(UI.file) ? UI.file : (Object.keys(fh)[0] || featureFiles()[0]);
    body = wholeFile(file, fh[file]);
    key = 'file:' + file + ':' + UI.feature + ':' + SDK_ID;
  }
  const shownFiles = following ? stepView(step).excerpts.map(x => x.file) : [key.split(':')[1]];
  const lagging = SDK_ID !== ALL.default_sdk && shownFiles.some(untranslated)
    ? `<div class="notyet">Not yet in ${esc(SV().label)}: showing the Python code.</div>` : '';
  if (!setHTML(pane, `<div class="code">${boundaryHTML(UI.shown)}<div class="chead">${tabs}${followBox}</div>${lagging}<pre>${body}</pre></div>`)) return;
  const pre = pane.querySelector('pre');
  fitCode(pre, following);
  if (key === lastCodeKey) pre.scrollTop = prev;
  else { const t = pre.querySelector('.ln.run') || pre.querySelector('.ln.feat'); pre.scrollTop = t ? Math.max(0, t.offsetTop - pre.clientHeight / 3) : 0; lastCodeKey = key; }
}

// Following execution, the excerpt is short: grow its type until it fills the pane.
const CODE_MIN = 14, CODE_MAX = 18;
function fitCode(pre, following) {
  if (!pre) return;
  if (!following) { pre.style.fontSize = ''; return; }
  let lo = CODE_MIN, hi = CODE_MAX;
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    pre.style.fontSize = mid + 'px';
    if (pre.scrollHeight <= pre.clientHeight) lo = mid; else hi = mid - 1;
  }
  pre.style.fontSize = lo + 'px';
  // then smaller still, until no line wraps: a wrapped call is harder to read than a smaller one
  const lines = [...pre.querySelectorAll('.ln')];
  const wraps = () => { const h = lines.map(l => l.offsetHeight).filter(Boolean); return h.length && Math.max(...h) > 1.5 * Math.min(...h); };
  while (lo > CODE_MIN && wraps()) pre.style.fontSize = --lo + 'px';
}
window.addEventListener('resize', () => { const pre = document.querySelector('#code pre'); fitCode(pre, UI.follow && UI.shown && !UI.file); });

// ---- timers: progress bars, linger, slow countdown -------------------------
function tick() {
  if (!SNAP) return;
  giveKeyboardBack();
  const dur = (SNAP.settings.activity_duration || 1) * 1000;
  const now = Date.now() / 1000;
  document.querySelectorAll('.bar i[data-until]').forEach(i => {
    const a = Number(i.dataset.start), b = Number(i.dataset.until);
    i.style.width = Math.min(100, ((now - a) / Math.max(0.001, b - a)) * 100) + '%';
  });
  document.querySelectorAll('.note[data-until]').forEach(e => {
    const left = Math.max(0, Math.ceil(Number(e.dataset.until) - now));
    e.textContent = left ? `Timer fires in ${left}s` : 'Timer due: waiting for the Worker';
  });
  document.querySelectorAll('.bar i[data-start]:not([data-until])').forEach(i => {
    i.style.width = Math.min(100, ((Date.now() - Number(i.dataset.start) * 1000) / dur) * 100) + '%';
  });
  if (UI.queue.length && Date.now() >= UI.shownUntil) { show(UI.queue.shift()); renderCode(); }
  // Slow motion counts down only while a task is waiting; otherwise it says why not.
  const t = SNAP.slow_next_at ? `next step in ${Math.max(0, Math.ceil(SNAP.slow_next_at - Date.now() / 1000))}s`
    : SNAP.mode === 'slow' ? (SNAP.next?.reason || '') : '';
  document.querySelectorAll('.holdtxt').forEach(e => (e.textContent = t));
  const sec = SNAP.slow_next_at ? Math.max(0, Math.ceil(SNAP.slow_next_at - Date.now() / 1000)) : null;
  document.querySelectorAll('.holdshort').forEach(e => (e.textContent = sec == null ? '' : ` · ${sec}s`));
}

// ---- events ---------------------------------------------------------------
// Find: count and list the runs a Visibility query matches, and show them in the Temporal UI
async function find(query) {
  const r = await post('/api/actions/find_runs', { query });
  if (r.error) { toast(esc(r.error)); return; }
  UI.tuiQuery = r.query;
  toast(`<b>${r.count.toLocaleString()}</b> ${esc(r.count === 1 ? IND().noun : IND().plural)} match <code>${esc(r.query)}</code>`);
  render();
}
document.addEventListener('submit', e => {
  if (!e.target.matches('form.find')) return;
  e.preventDefault();
  find($('findq').value.trim());
});
document.addEventListener('click', async e => {
  if (UI.pop && !LANDING && !e.target.closest('.pop:not(.menu), [data-act="pop"]')) setPop(null);
  const el = e.target.closest('[data-act]');
  if (!el || el.tagName === 'INPUT' || el.tagName === 'SELECT') return;
  const v = el.dataset.v;
  try {
    switch (el.dataset.act) {
      case 'home': goHome(); break;
      case 'select': UI.selected = el.dataset.o; UI.tuiQuery = null; render(); break;
      case 'find-eg': { const q = $('findq'); q.value = v; q.focus(); find(v); break; }
      case 'place': { const r = await post(`/api/actions/${v}`); if (r.error) { toast(esc(r.error)); break; } UI.selected = r.order_id; UI.tuiQuery = null; toast(`Started ${v === 'place_standalone' ? 'Standalone Activity' : 'Workflow'} <code>${esc(r.order_id)}</code>${onCloud() ? ' on Temporal Cloud' : ''}`); break; }
      case 'bulk': {
        const switched = SNAP.mode !== 'auto';
        if (switched) await put('/api/mode', { mode: 'auto' });
        const r = await post('/api/actions/place_bulk_orders', { role: v });
        toast(r.error ? esc(r.error) : `${switched ? 'Switched to Auto. ' : ''}Starting ${r.total.toLocaleString()} Workflows <code>${esc(r.bulk)}*</code>`);
        break;
      }
      case 'approve': { const r = await post('/api/actions/approve', { order_id: el.dataset.o }); toast(r.error ? esc(r.error) : `Signal <code>${esc(W().approve)}</code> sent to <code>${esc(r.order_id)}</code>`); break; }
      case 'update': { const r = await post('/api/actions/send_update', { order_id: selected()?.id }); if (r.error) toast(esc(r.error)); break; }
      case 'cancel': { const r = await post('/api/actions/cancel_order', { order_id: el.dataset.o }); toast(r.error ? esc(r.error) : `Cancel requested for <code>${esc(r.order_id)}</code>`); break; }
      case 'correct': { const r = await post('/api/actions/retry_with_correction', { order_id: el.dataset.o }); toast(r.error ? esc(r.error) : `Signal <code>${esc(W().correct)}</code> sent to <code>${esc(r.order_id)}</code>`); break; }
      case 'copy': await navigator.clipboard.writeText(v); toast('Copied'); break;
      case 'how': UI.how = v; render(); break;
      case 'query': { const r = await post('/api/actions/query_status', { order_id: selected()?.id }); if (r.error) toast(esc(r.error)); break; }
      case 'mode': await put('/api/mode', { mode: v }); if (v === 'step') toast('Step mode: Activity duration set to 1.0s'); break;
      case 'next': await post('/api/next'); break;
      case 'service': {
        if (v === ACC().service) break;
        toast(v === 'cloud' ? 'Switching to Temporal Cloud…' : 'Back on the Dev server');
        await put('/api/service', { service: v });
        if (v === 'cloud') toast('On Temporal Cloud. Runs here are real Cloud Workflows.');
        break;
      }
      case 'access': {
        const r = await post(`/api/actions/${v}`);
        toast(r.error ? esc(r.error) : v === 'allow_outside' ? `${esc(feature().outside.label)} added to the allowlist` : 'Allowlist reset: only the ' + esc(IND().plural) + ' team');
        break;
      }
      case 'worker': {
        const team = el.dataset.team;
        await post(`/api/worker/${v}${team ? `?team=${encodeURIComponent(team)}` : ''}`);
        toast(`${team ? `${esc(team)} ` : ''}Worker ${v === 'kill' ? 'process killed' : 'restarted'}.`);
        break;
      }
      case 'file': UI.file = v; UI.follow = false; renderCode(); break;
      case 'pop': setPop(UI.pop === v ? null : v); break;
    }
  } catch (err) { toast(esc(err.message)); }
});
document.addEventListener('change', e => {
  const el = e.target;
  // a picked dropdown keeps focus, which would swallow the → / N step shortcut, so let go of it
  if (el.tagName === 'SELECT') el.blur();
  if (el.id === 'feature') {
    UI.feature = el.value; UI.file = null; UI.tuiQuery = null; lastCodeKey = null;
    if (!feature().outside && onCloud()) put('/api/service', { service: 'dev' }).catch(err => toast(esc(err.message)));
    render();
  }
  if (el.id === 'sdk') useSdk(el.value);
  if (el.id === 'industry') put('/api/industry', { industry: el.value }).catch(err => toast(esc(err.message)));
  if (el.id === 'follow') { UI.follow = el.checked; UI.file = null; lastCodeKey = null; renderCode(); }
  if (el.dataset.knob && el.type === 'checkbox') put('/api/settings', { [el.dataset.knob]: el.checked }).catch(err => toast(esc(err.message)));
});
let knobT;
document.addEventListener('input', e => {
  const el = e.target;
  if (!el.dataset.knob || el.type !== 'range') return;
  const k = KN()[el.dataset.knob];
  document.querySelector(`[data-out="${k.id}"]`).textContent = fmt(k, Number(el.value));
  clearTimeout(knobT);
  knobT = setTimeout(() => put('/api/settings', { [k.id]: Number(el.value) }).catch(err => toast(esc(err.message))), 150);
});
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && UI.pop) { setPop(null); return; }
  // an order's row is a button: Enter or Space opens it
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.order.line')) { e.preventDefault(); e.target.click(); return; }
  if (LANDING || !SNAP || SNAP.mode !== 'step' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key !== 'ArrowRight' && e.key !== 'n' && e.key !== 'N') return;
  // Only typing and the controls → moves (a dropdown, a slider) keep the key; a checkbox or button doesn't need it
  const t = e.target, typing = t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && !['checkbox', 'radio', 'range', 'button'].includes(t.type));
  if (typing || ((t.tagName === 'SELECT' || t.type === 'range') && e.key === 'ArrowRight')) return;
  e.preventDefault();
  if (!SNAP.next || !SNAP.next.ready) { if (SNAP.next && SNAP.next.reason) toast(esc(SNAP.next.reason)); return; }
  post('/api/next').catch(err => toast(esc(err.message)));
});

let LANDING = false;   // the start screen is showing instead of the panel (landing.js)
let pending = null;    // an Industry this browser asked for, sent to the server with the next snapshot
// Draw the panel, in the asked Industry if it's a real one.
function startPanel(industry) {
  LANDING = false;
  document.body.classList.remove('on-landing');
  pending = industry && ALL.catalogs[industry] ? industry : null;
  CAT = null;  // the start screen replaced the shell, so draw it again
  useIndustry(pending || (SNAP && SNAP.industry) || ALL.default);
  if (SNAP) onSnapshot();
}
function startFromLanding(industry, sdk) {
  startPanel(industry);
  useSdk(sdk);
}
// Home: back to the start screen. The runs keep going in Temporal.
function goHome() {
  const url = new URL(location.href);
  url.searchParams.delete('industry');
  url.searchParams.delete('sdk');
  history.replaceState(null, '', url);
  LANDING = true;
  showLanding();
}
function onSnapshot() {
  if (pending) {  // tell the server once, then follow whatever it shows
    const ask = pending;
    pending = null;
    if (SNAP.industry !== ask) { put('/api/industry', { industry: ask }).catch(err => toast(esc(err.message))); return; }
  }
  useIndustry(SNAP.industry);
  chooseFocus(); render();
}

let NOTICE_HTML = null;  // the Temporal notice, restored once the app answers
async function boot() {
  NOTICE_HTML ??= $('notice').innerHTML;
  try {
    ALL = await api('/api/features');
  } catch (err) {
    const n = $('notice');
    n.textContent = `Tempo app isn't answering (${err.message}). Retrying…`;
    n.hidden = false;
    setTimeout(boot, 2000);
    return;
  }
  $('notice').innerHTML = NOTICE_HTML;
  $('notice').hidden = true;
  // ?sdk= in the link, else this browser's last choice, picks the SDK the code is shown in
  let saved = null;
  try { saved = localStorage.getItem('tempo-sdk'); } catch (err) {}
  const params = new URLSearchParams(location.search);
  SDK_ID = [params.get('sdk'), saved].find(id => id && ALL.sdks.some(s => s.id === id)) || ALL.default_sdk;
  // A plain link opens the start screen; ?industry= or ?sdk= go straight to the panel, so an instructor can share a link to it
  if (params.has('industry') || params.has('sdk')) startPanel(params.get('industry'));
  else { LANDING = true; showLanding(); }
  const es = new EventSource('/api/events');
  es.onmessage = ev => {
    SNAP = JSON.parse(ev.data);
    if (LANDING) updateLanding(); else onSnapshot();
  };
  setInterval(tick, 200);
}
boot();
