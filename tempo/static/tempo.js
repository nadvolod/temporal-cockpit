// Tempo: draws the snapshot the server streams over SSE.
const $ = id => document.getElementById(id);
const byText = key => (a, b) => a[key].localeCompare(b[key], undefined, { sensitivity: 'base' });
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const inRanges = (n, ranges) => (ranges || []).some(([a, b]) => n >= a && n <= b);

let ALL = null;   // /api/features: every Industry's catalog
let CAT = null;   // the shown Industry's catalog
let SNAP = null;  // latest snapshot
let SDK_ID = null;  // the SDK this browser shows; chosen here, never sent to the server (docs/adr/0002)
const UI = { feature: null, selected: null, follow: true, file: null, panel: true, htab: 'traffic', trafficOpen: false, how: 'cli', shown: null, shownUntil: 0, queue: [] };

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
  if (k.options && k.options.length) return (k.options.find(([value]) => value === v) || [v, v])[1];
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
function excerpt(file, ranges, hl) {
  const total = FV(file).files[file].split('\n').length, out = [];
  (ranges || []).forEach(([a, b], i) => {
    if (i) out.push('<div class="ln gap"><span class="n">⋯</span></div>');
    for (let n = Math.max(1, a - 1); n <= Math.min(total, b + 1); n++)
      out.push(line(file, n, inRanges(n, hl) ? 'run' : inRanges(n, [[a, b]]) ? '' : 'dim'));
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
const STATE_LABEL = { running: 'running', waiting: 'waiting', completed: 'completed', compensating: 'compensating', compensated: 'compensated', failed: 'failed' };
const ICON = { done: '✓', failed: '✕', retry: '↻', waiting: '‖', compensated: '↶', compensating: '↶', skipped: '–', fallback: '⤳' };
function subStepsHTML(o) {
  const r = o.remote;
  if (!r || !r.workflow) return '';
  return `<span class="substeps"><span class="team">${esc(r.namespace)}</span>${stepperRows(r.workflow).map(s => {
    const st = r.steps[s.key] || { status: 'pending' };
    return `<span class="step ${esc(st.status)}"><span class="ic">${ICON[st.status] || '·'}</span>${esc(s.label)}</span>`;
  }).join('')}</span>`;
}
// A run's steps read as one line, like a bar of music: a dot per step, the line filled up to
// where the run has got to. A step's own glyph sits in its dot; a done step draws a check.
const BEAT_ICON = { failed: '✕', retry: '↻', compensated: '↶', compensating: '↶', fallback: '⤳' };
function stepperHTML(o) {
  const rows = stepperRows(o.workflow);
  const remote = o.remote && o.remote.workflow ? rows.find(s => s.key === o.remote.step) : null;
  return `<div class="beats" style="grid-template-columns:repeat(${rows.length},minmax(0,1fr))">${rows.map(s => {
    const st = o.steps[s.key];
    const att = st.attempt > 1 && ['running', 'retry', 'done', 'failed'].includes(st.status) ? ` <span class="tnum">${esc(st.attempt)}/${esc(o.settings.max_attempts)}</span>` : '';
    return `<span class="beat ${esc(st.status)}"><i>${BEAT_ICON[st.status] || ''}</i><span class="bl">${esc(s.label)}${att}</span></span>`;
  }).join('')}</div>${remote ? `<div class="subrow">${esc(remote.label)} runs in ${subStepsHTML(o)}</div>` : ''}`;
}
function orderCard(o) {
  const steps = Object.values(o.steps);
  // a step that fell back stays on the card until another step has something to say
  const active = steps.find(st => ['running', 'retry', 'waiting', 'failed', 'compensating'].includes(st.status))
    || steps.find(st => st.status === 'fallback');
  // a running step with `until` is racing a deadline Timer: its bar counts the deadline down
  const timer = steps.find(st => ['waiting', 'running'].includes(st.status) && st.until);
  const running = steps.find(st => st.status === 'running' && st.started_at && !st.until);
  const what = timer && timer.status === 'running' ? 'Deadline in' : 'Timer fires in';
  const awaiting = o.awaiting && (IND().text[o.awaiting] || o.awaiting);
  return `<div class="order ${UI.selected === o.id ? 'sel' : ''} ${esc(o.status)}" data-act="select" data-o="${esc(o.id)}">
    <header><span class="who"><span class="id">${esc(o.id)}</span><span class="meta">${esc(o.items)}</span></span>
      <span class="sum"><span class="amount tnum">$${esc(Number(o.total).toLocaleString('en-US'))}</span>
      ${['running', 'waiting'].includes(o.status) ? '' : `<span class="state ${esc(o.status)}">${esc(STATE_LABEL[o.status] || o.status)}</span>`}</span></header>
    ${stepperHTML(o)}
    ${timer ? `<div class="bar timer"><i data-start="${timer.started_at}" data-until="${timer.until}"></i></div><div class="note" data-until="${timer.until}" data-what="${what}">${esc(timer.note)}</div>` : ''}
    ${o.status === 'waiting' ? `<div class="cta"><span><b>Waiting for ${esc(awaiting || 'you')}.</b> The Workflow is parked on <code>${esc(W().wait)}</code> until it gets a Signal.</span>${signalButton(o)}</div>` : ''}
    ${running ? `<div class="bar"><i data-start="${running.started_at}"></i></div>` : ''}
    ${active && active.note && active.status !== 'waiting' && !timer ? `<div class="note ${active.status === 'failed' ? 'bad' : ''}">${esc(active.note)}</div>` : ''}
  </div>`;
}
const SIGNALS = { approval: ['approve', 'approve'], correction: ['correct', 'correct'] };  // awaiting -> [action, word]
function signalButton(o, suffix = '') {
  const [act, word] = SIGNALS[o.awaiting] || SIGNALS.approval;
  return `<button type="button" class="btn signal" data-act="${act}" data-o="${esc(o.id)}">Send ${esc(W()[word])} Signal${suffix}</button>`;
}
function trafficText(t) {
  const base = (t.lane || '').split(':').pop();
  const lane = base === 'activity' ? 'activity' : base === 'nexus' ? 'Nexus' : (t.sticky ? 'sticky workflow' : 'workflow');
  const who = t.team && t.team !== 'main' ? `${t.team} Worker` : 'Worker';
  if (t.phase === 'poll') return `${who} polls the ${lane} queue`;
  if (t.phase === 'released') return `${lane} poll released`;
  if (t.phase === 'recalled') return `${lane} poll recalled, it will be held`;
  if (t.phase === 'empty') return `← no task, the poll returns empty`;
  if (t.phase === 'task') return base === 'activity' ? `→ task: ${t.activity}(${t.workflow_id}) attempt ${t.attempt}`
    : base === 'nexus' ? `→ Nexus task: ${t.activity} for ${t.workflow_id}`
    : `→ Workflow task: ${t.workflow_id}${t.activity === 'query' ? ' (Query)' : ''}`;
  if (t.outcome === 'completed') return `${who} reports: ${t.activity} completed`;
  if (t.outcome === 'failed') return `${who} reports: ${t.activity} failed · ${t.failure}`;
  if (t.outcome === 'canceled') return `${who} reports: ${t.activity} canceled`;
  if (t.outcome === 'rejected') return `${who} reports ${t.activity || 'a Workflow task'} too late: Temporal already timed it out or canceled it`;
  return `${who} reports: ${t.commands.length ? t.commands.map(c => c.replace('COMMAND_TYPE_', '').toLowerCase()).join(', ') : 'no commands, waiting'}`;
}
function bottomHTML(o) {
  if (UI.htab === 'traffic') {
    // Repeats in a row (a Worker polling an empty queue) fold into one line with a count
    const runs = [];
    for (const t of SNAP.traffic.slice(-120)) {
      const text = trafficText(t), team = t.team && t.team !== 'main' ? t.team : '';
      const last = runs[runs.length - 1];
      if (last && last.text === text && last.team === team) { last.n++; last.at = t.at; continue; }
      const cls = t.outcome === 'failed' ? 'e-fail' : t.phase === 'task' ? 'e-ok' : ['poll', 'empty', 'released', 'recalled'].includes(t.phase) ? 'e-dim' : '';
      runs.push({ text, team, cls, n: 1, at: t.at });
    }
    const clock = at => at ? new Date(at * 1000).toLocaleTimeString([], { hour12: false }) : '';
    const rows = runs.slice(-40).map(r => `<div title="${esc(r.text)}"><time class="tnum">${clock(r.at)}</time>${r.team ? `<span class="tteam">${esc(r.team)}</span>` : ''}<span class="${r.cls}">${esc(r.text)}</span>${r.n > 1 ? `<span class="x">×${r.n}</span>` : ''}</div>`);
    return `<div class="hist" id="hist">${rows.join('') || '<div class="empty">No traffic yet.</div>'}</div>`;
  }
  if (UI.htab === 'shipment' && o && o.remote)
    return `<div class="hist" id="hist">${o.remote.history.map(h => `<div><span class="n">${h.n}</span><span class="${h.cls}">${esc(h.text)}</span></div>`).join('')}</div>`;
  return '';
}
function modeHTML() {
  const n = SNAP.next || {};
  return `<span class="modes" role="group" aria-label="Run mode">${[['step', 'Step', 'One step each time you press Next step'], ['auto', 'Auto', 'Steps run as fast as the Worker goes'], ['slow', 'Slow motion', 'One step every 5 seconds']].map(([v, l, t]) =>
    `<button type="button" data-act="mode" data-v="${v}" aria-pressed="${SNAP.mode === v}" title="${t}">${l}</button>`).join('')}</span>
    ${SNAP.mode === 'step' ? `<button type="button" class="btn primary sm" data-act="next" ${n.ready ? '' : 'disabled'} title="Shortcut: → or N">Next step ›</button>${n.reason ? `<span class="nextwhy">${esc(n.reason)}</span>` : ''}` : ''}
    ${SNAP.mode === 'slow' ? '<span class="holdtxt mono"></span>' : ''}
`;
}
function workerRow(id, name, up) {
  const team = id === 'main' ? '' : ` data-team="${esc(id)}"`;
  return `<span class="wrow"><span class="alive ${up ? 'up' : 'down'}"><span class="dot"></span>${esc(name)} ${up ? 'running' : 'stopped'}</span>
    ${up ? `<button type="button" class="btn quiet danger" data-act="worker" data-v="kill"${team}>Kill</button>` : `<button type="button" class="btn quiet ok" data-act="worker" data-v="restart"${team}>Restart</button>`}</span>`;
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
  const team = feature().team;
  if (!team) return `<span class="wline"><span class="alive ${SNAP.worker_running ? 'up' : 'down'}"><span class="dot"></span>Worker ${SNAP.worker_running ? 'running' : 'stopped'}</span>
    ${SNAP.worker_running ? '<button type="button" class="btn quiet danger" data-act="worker" data-v="kill">Kill Worker</button>' : '<button type="button" class="btn quiet ok" data-act="worker" data-v="restart">Restart Worker</button>'}</span>
    ${timersLesson() ? phasesHTML() : usageHTML()}`;
  const w = SNAP.workers || {};
  return workerRow('main', `${IND().plural} Worker`, SNAP.worker_running) + usageHTML() + workerRow(team.id, `${team.label} Worker`, !!w[team.id]);
}
function knobsHTML() {
  const hot = feature().knobs;
  return `<div class="knobs">${CAT.knobs.map(k => {
    const v = SNAP.settings[k.id];
    if (k.options && k.options.length) return `<div class="knob ${hot.includes(k.id) ? 'hot' : ''}"><div class="top"><label for="k-${k.id}">${esc(k.label)}</label></div>
      <select id="k-${k.id}" data-knob="${k.id}">${k.options.map(([value, label]) => `<option value="${esc(value)}" ${value === v ? 'selected' : ''}>${esc(label)}</option>`).join('')}</select></div>`;
    if (typeof k.default === 'boolean') return `<div class="knob ${hot.includes(k.id) ? 'hot' : ''}"><label class="switch" for="k-${k.id}"><span class="top" style="flex:1">${esc(k.label)}</span><input type="checkbox" id="k-${k.id}" data-knob="${k.id}" ${v ? 'checked' : ''}></label></div>`;
    return `<div class="knob ${hot.includes(k.id) ? 'hot' : ''}"><div class="top"><label for="k-${k.id}">${esc(k.label)}</label><output data-out="${k.id}">${fmt(k, v)}</output></div>
      <input type="range" id="k-${k.id}" data-knob="${k.id}" min="${k.min}" max="${k.max}" step="${k.step}" value="${v}"></div>`;
  }).join('')}</div>`;
}
function actionsHTML() {
  const waiting = what => SNAP.orders.find(o => o.status === 'waiting' && o.awaiting === what);
  const w = waiting('approval'), c = waiting('correction');
  const sel = selected();
  const fix = feature().actions.includes('retry_with_correction');
  // One row per message: its kind, its name in code, and the run it goes to. The Signal row
  // lights up amber while a run waits for it, the same color as the run's waiting step.
  const row = (kind, word, to, attrs, cls = '') => `<button type="button" class="send ${cls}" ${attrs}><small>${kind}</small><code>${esc(word)}</code><span class="to">${esc(to)}</span></button>`;
  const sig = fix ? [c, 'correct', 'correct'] : [w, 'approve', 'approve'];
  return `${sig[0] ? row('Signal', W()[sig[2]], sig[0].id, `data-act="${sig[1]}" data-o="${esc(sig[0].id)}"`, 'wanted')
      : row('Signal', W()[sig[2]], `no ${IND().noun} waiting`, 'disabled')}
    ${row('Query', W().query, sel ? sel.id : '', `data-act="query" ${sel ? '' : 'disabled'}`)}
    ${!sel || (CAT.updates?.[sel.workflow] || []).length ? row('Update', W().update, sel ? sel.id : '', `data-act="update" ${sel ? '' : 'disabled'}`) : ''}`;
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
  const href = `${SNAP.temporal_ui}/namespaces/default/workflows/${encodeURIComponent(m.workflow_id)}`;
  const body = UI.how === 'cli'
    ? `<div class="cli-row"><code>${esc(m.cli)}</code>${copy(m.cli)}</div>`
    : `<div class="ui-where"><a href="${esc(href)}" target="_blank" rel="noopener">${esc(m.workflow_id)} ↗</a> › ${esc(m.where)}</div>
       ${m.fields.map(([k, v]) => `<div class="cli-row"><span class="fname">${esc(k)}</span><code>${esc(v)}</code>${copy(v)}</div>`).join('')}`;
  return `<div class="cli"><div class="modes">${tab('cli', 'CLI')}${tab('ui', 'Temporal UI')}</div>${body}</div>`;
}
function placeHTML() {
  // One primary button: the everyday run. The others are variations on it.
  const t = IND().text, btn = (v, text, cls = 'primary') => `<button type="button" class="btn ${cls}" data-act="place" data-v="${v}">${esc(text)}</button>`;
  if (feature().actions.includes('place_resumable_order')) return btn('place_resumable_order', t.place_resumable);
  if (feature().actions.includes('place_nexus_order')) return btn('place_nexus_order', t.place_nexus);
  // 1,000 runs can't be stepped one by one, so outside Auto the button says it switches to Auto first
  const bulk = role => SNAP.mode === 'auto'
    ? `<button type="button" class="btn" data-act="bulk" data-v="${role}" title="Place 1,000 ${esc(IND().plural)} at once">Place 1,000</button>`
    : `<button type="button" class="btn" data-act="bulk" data-v="${role}" title="1,000 runs are too many to step through: this switches Execution to Auto, then places them">Place 1,000 in Auto</button>`;
  if (feature().actions.includes('place_timer_order')) return `${btn('place_timer_order', t.place_timer)}${bulk('timer')}`;
  return `${btn('place_order', `Place ${IND().noun}`)}
    ${btn('place_large_order', t.place_large.replace('{amount}', (SNAP.settings.approval_threshold + Number(t.large_extra)).toLocaleString('en-US')), '')}
    ${bulk('main')}`;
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
  $('root').innerHTML = `<div class="tempo">
    <div class="panes ${UI.panel ? '' : 'collapsed'}" id="panes">
      <section class="pane opane">
        <h2 class="ptitle">${esc(IND().pane)}</h2><div class="row" id="place"></div>
        <div id="bulk"></div>
        <div class="olist" id="orders"></div>
        <div class="sub ${UI.trafficOpen ? 'open' : ''}" id="sub"><div class="subhead"><div class="htabs"><button type="button" data-act="htab" data-v="traffic" id="tab-traffic">Worker traffic</button><button type="button" data-act="htab" data-v="shipment" id="tab-shipment" hidden>Shipment</button></div>
          <button type="button" class="btn quiet" data-act="more" id="more" aria-expanded="${!!UI.trafficOpen}">${UI.trafficOpen ? 'Show less' : 'Show all'}</button></div><div id="bottom"></div></div>
      </section>
      <section class="pane codepane" id="code"></section>
      <section class="pane ctl" id="panel" aria-label="Control panel">
        <div class="ctl-rail"><button type="button" data-act="panel" title="Open the control panel"><span>‹</span><span class="vert">Controls</span></button><div class="rail-status" id="rail"></div></div>
        <div class="ctl-body">
          <div class="ph"><h2 class="ptitle">Controls</h2><button type="button" class="btn quiet" data-act="panel">Collapse ›</button></div>
          <div class="psec pair">
            <div><label class="label" for="industry">Industry</label>
              <select id="industry" class="fsel">${[...ALL.industries].sort(byText('label')).map(i => `<option value="${esc(i.id)}">${esc(i.label)}</option>`).join('')}</select></div>
            <div><label class="label" for="sdk">SDK</label>
              <select id="sdk" class="fsel">${ALL.sdks.map(s => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join('')}</select></div>
            <div><label class="label" for="feature">Teaching</label>
              <select id="feature" class="fsel" data-act="feature">${[...CAT.features].sort(byText('title')).map(f => `<option value="${esc(f.id)}">${esc(f.title)}</option>`).join('')}</select></div></div>
          <div class="psec"><span class="label">Execution</span><div class="row" id="mode"></div></div>
          <div class="psec"><span class="label">Worker</span><div class="row" id="worker"></div></div>
          <div class="psec"><span class="label">Send to a ${esc(IND().noun)}</span><div class="sends" id="actions"></div><div id="query"></div></div>
          <div class="psec"><span class="label">Settings</span><div id="knobs"></div></div>
        </div>
      </section>
    </div>
    <footer class="credit">Built with <span class="heart" aria-label="love">♥</span> by <a href="https://github.com/nadvolod" target="_blank" rel="noopener">Nikolay Advolodkin</a>
      · <a href="https://github.com/nadvolod/temporal-cockpit" target="_blank" rel="noopener">Source code</a></footer></div>`;
  $('feature').value = UI.feature;
  $('industry').value = CAT.industry.id;
  $('sdk').value = SDK_ID;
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
  render();
}
function render() {
  if (!SNAP) return;
  $('notice').hidden = SNAP.temporal_ok;
  const o = selected();
  if (o && !UI.selected) UI.selected = o.id;
  const hasShipment = !!(o && o.remote);
  $('tab-shipment').hidden = !hasShipment;
  if (UI.htab === 'shipment' && !hasShipment) UI.htab = 'traffic';
  $('tab-shipment').setAttribute('aria-pressed', UI.htab === 'shipment');
  setHTML($('place'), placeHTML());
  setHTML($('bulk'), bulkHTML());
  setHTML($('orders'), SNAP.orders.length ? SNAP.orders.map(orderCard).join('') : `<div class="empty">No ${esc(IND().plural)} yet. Place one to start a Workflow.</div>`);
  $('tab-traffic').setAttribute('aria-pressed', UI.htab === 'traffic');
  if (setHTML($('bottom'), bottomHTML(o))) { const h = $('hist'); if (h) h.scrollTop = h.scrollHeight; }
  setHTML($('mode'), modeHTML());
  setHTML($('worker'), workerHTML());
  if (!renderedKnobs) { $('knobs').innerHTML = knobsHTML(); renderedKnobs = true; } else syncKnobs();
  setHTML($('actions'), actionsHTML());
  // a short screen can't fit the whole panel: bring a new reply into view instead of making you scroll
  // the last Query, Signal or Update stays shown only in Lessons that run the same Workflow type
  const sentTo = SNAP.manual && SNAP.orders.find(o => o.id === SNAP.manual.workflow_id);
  const sentHere = !SNAP.manual || !sentTo || sentTo.workflow === feature().workflow;
  if (setHTML($('query'), sentHere ? (SNAP.query ? `<div class="queryout">${esc(SNAP.query)}</div>` : '') + manualHTML(SNAP.manual) : '') && SNAP.manual && sentHere)
    $('query').scrollIntoView({ block: 'nearest' });
  setHTML($('rail'), `<span class="rdot ${SNAP.worker_running ? 'up' : 'down'}" title="Worker"></span>
    <span class="rmode rfeat">${esc(IND().label)}</span><span class="rmode rfeat">${esc(feature().title)}</span><span class="rmode">${SNAP.mode.toUpperCase()}</span>
    ${SNAP.mode === 'step' ? `<button type="button" class="btn primary sm" data-act="next" ${SNAP.next.ready ? '' : 'disabled'} title="Next step (→)">›</button>` : ''}`);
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
  const followBox = `<span class="cstatus"><span class="holdtxt"></span><label class="follow"><input type="checkbox" id="follow" data-act="follow" ${UI.follow ? 'checked' : ''}> Follow</label></span>`;
  // The run in Temporal's own UI: the selected one, or its remote run while that tab is open
  const o = selected(), target = UI.htab === 'shipment' && o && o.remote ? o.remote : o;
  const tlink = `<a class="tlink" target="_blank" rel="noopener" href="${esc(target
    ? `${SNAP.temporal_ui}/namespaces/${target.namespace || 'default'}/workflows/${target.id}`
    : `${SNAP.temporal_ui}/namespaces/default/workflows`)}" title="${target ? `Open ${esc(target.id)} in the Temporal UI` : 'Open the Temporal UI'}">Open in Temporal UI ↗</a>`;
  let body, head = '', key, mood = '';
  if (following) {
    const star = isHot(step) ? `<span class="hot">★ ${esc(feature().title)}</span>` : '';
    const view = stepView(step);
    // A run parked on a human glows amber, like its waiting step on the card
    const run = SNAP.orders.find(x => x.id === step.order_id);
    if (run && run.steps[step.key] && run.steps[step.key].status === 'waiting') mood = 'waiting';
    head = `<div class="stepbar"><small>${star}${esc(step.order_id)}</small><span class="steplabel">${esc(view.label)}</span></div>`;
    body = view.excerpts.map(x => `<div class="sec ${x.active ? 'on' : ''}"><div class="sh2"><span>${esc(label(x.file))}</span><span>${esc(x.who)}</span>${x.active ? '<span class="now">● executing</span>' : ''}</div>${excerpt(x.file, x.ranges, x.active ? x.highlight : [])}</div>`).join('');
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
  if (!setHTML(pane, `<div class="code ${mood}">${boundaryHTML(UI.shown)}<div class="chead">${tabs}<span class="sp"></span>${tlink}</div>${lagging}${head}<pre>${body}</pre>
    <div class="cfoot"><span>${following ? 'Following the running line. Pick a file to browse it.' : 'Highlighted: the feature you are teaching.'}</span>${followBox}</div></div>`)) return;
  const pre = pane.querySelector('pre');
  fitCode(pre, following);
  if (key === lastCodeKey) pre.scrollTop = prev;
  else { const t = pre.querySelector('.ln.run') || pre.querySelector('.ln.feat'); pre.scrollTop = t ? Math.max(0, t.offsetTop - pre.clientHeight / 3) : 0; lastCodeKey = key; }
}

// Following execution, the excerpt is short: grow its type until it fills the pane, but only
// as far as its longest line still fits on one row, so code never wraps mid-word.
const CODE_MIN = 13, CODE_MAX = 18, MONO_ADVANCE = 0.6;  // JetBrains Mono: 0.6em per character
function fitCode(pre, following) {
  if (!pre) return;
  if (!following) { pre.style.fontSize = ''; return; }
  // a row is: border, the 4em line-number gutter, the source, and its right padding
  const longest = Math.max(1, ...[...pre.querySelectorAll('.ln .src')].map(l => l.textContent.length));
  const wide = Math.floor((pre.clientWidth - 24) / ((longest + 4 / MONO_ADVANCE + 1) * MONO_ADVANCE));
  let lo = CODE_MIN, hi = Math.max(CODE_MIN, Math.min(CODE_MAX, wide));
  while (lo < hi) {
    const mid = Math.ceil((lo + hi) / 2);
    pre.style.fontSize = mid + 'px';
    if (pre.scrollHeight <= pre.clientHeight) lo = mid; else hi = mid - 1;
  }
  pre.style.fontSize = lo + 'px';
}
window.addEventListener('resize', () => { const pre = document.querySelector('#code pre'); fitCode(pre, UI.follow && UI.shown && !UI.file); });

// ---- timers: progress bars, linger, slow countdown -------------------------
function tick() {
  if (!SNAP) return;
  const dur = (SNAP.settings.activity_duration || 1) * 1000;
  const now = Date.now() / 1000;
  document.querySelectorAll('.bar i[data-until]').forEach(i => {
    const a = Number(i.dataset.start), b = Number(i.dataset.until);
    i.style.width = Math.min(100, ((now - a) / Math.max(0.001, b - a)) * 100) + '%';
  });
  document.querySelectorAll('.note[data-until]').forEach(e => {
    const left = Math.max(0, Math.ceil(Number(e.dataset.until) - now));
    e.textContent = left ? `${e.dataset.what || 'Timer fires in'} ${left}s` : 'Timer due: waiting for the Worker';
  });
  document.querySelectorAll('.bar i[data-start]:not([data-until])').forEach(i => {
    i.style.width = Math.min(100, ((Date.now() - Number(i.dataset.start) * 1000) / dur) * 100) + '%';
  });
  if (UI.queue.length && Date.now() >= UI.shownUntil) { show(UI.queue.shift()); renderCode(); }
  // Slow motion counts down only while a task is waiting; otherwise it says why not.
  const t = SNAP.slow_next_at ? `next step in ${Math.max(0, Math.ceil(SNAP.slow_next_at - Date.now() / 1000))}s`
    : SNAP.mode === 'slow' ? (SNAP.next?.reason || '') : '';
  document.querySelectorAll('.holdtxt').forEach(e => (e.textContent = t));
}

// ---- events ---------------------------------------------------------------
document.addEventListener('click', async e => {
  const el = e.target.closest('[data-act]');
  if (!el || el.tagName === 'INPUT' || el.tagName === 'SELECT') return;
  const v = el.dataset.v;
  try {
    switch (el.dataset.act) {
      case 'select': UI.selected = el.dataset.o; render(); break;
      case 'place': { const r = await post(`/api/actions/${v}`); if (r.error) { toast(esc(r.error)); break; } UI.selected = r.order_id; toast(`Started Workflow <code>${esc(r.order_id)}</code>`); break; }
      case 'bulk': {
        const switched = SNAP.mode !== 'auto';
        if (switched) await put('/api/mode', { mode: 'auto' });
        const r = await post('/api/actions/place_bulk_orders', { role: v });
        toast(r.error ? esc(r.error) : `${switched ? 'Switched to Auto. ' : ''}Starting ${r.total.toLocaleString()} Workflows <code>${esc(r.bulk)}*</code>`);
        break;
      }
      case 'approve': { const r = await post('/api/actions/approve', { order_id: el.dataset.o }); toast(r.error ? esc(r.error) : `Signal <code>${esc(W().approve)}</code> sent to <code>${esc(r.order_id)}</code>`); break; }
      case 'update': { const r = await post('/api/actions/send_update', { order_id: selected()?.id }); if (r.error) toast(esc(r.error)); break; }
      case 'correct': { const r = await post('/api/actions/retry_with_correction', { order_id: el.dataset.o }); toast(r.error ? esc(r.error) : `Signal <code>${esc(W().correct)}</code> sent to <code>${esc(r.order_id)}</code>`); break; }
      case 'copy': await navigator.clipboard.writeText(v); toast('Copied'); break;
      case 'how': UI.how = v; render(); break;
      case 'query': { const r = await post('/api/actions/query_status', { order_id: selected()?.id }); if (r.error) toast(esc(r.error)); break; }
      case 'mode': await put('/api/mode', { mode: v }); if (v === 'step') toast('Step mode: Activity duration set to 1.0s'); break;
      case 'next': await post('/api/next'); break;
      case 'worker': {
        const team = el.dataset.team;
        await post(`/api/worker/${v}${team ? `?team=${encodeURIComponent(team)}` : ''}`);
        toast(`${team ? `${esc(team)} ` : ''}Worker ${v === 'kill' ? 'process killed' : 'restarted'}.`);
        break;
      }
      case 'file': UI.file = v; UI.follow = false; renderCode(); break;
      case 'htab': UI.htab = v; render(); break;
      case 'more': {
        UI.trafficOpen = !UI.trafficOpen;
        $('sub').classList.toggle('open', UI.trafficOpen);
        el.textContent = UI.trafficOpen ? 'Show less' : 'Show all';
        el.setAttribute('aria-expanded', UI.trafficOpen);
        const h = $('hist'); if (h) h.scrollTop = h.scrollHeight;
        break;
      }
      case 'panel': UI.panel = !UI.panel; $('panes').classList.toggle('collapsed', !UI.panel); try { localStorage.setItem('tempo-panel', UI.panel ? '1' : '0'); } catch (err) {} break;
    }
  } catch (err) { toast(esc(err.message)); }
});
document.addEventListener('change', e => {
  const el = e.target;
  // a picked dropdown keeps focus, which would swallow the → / N step shortcut, so let go of it
  if (el.tagName === 'SELECT') el.blur();
  if (el.id === 'feature') { UI.feature = el.value; UI.file = null; lastCodeKey = null; render(); }
  if (el.id === 'sdk') useSdk(el.value);
  if (el.id === 'industry') put('/api/industry', { industry: el.value }).catch(err => toast(esc(err.message)));
  if (el.id === 'follow') { UI.follow = el.checked; UI.file = null; lastCodeKey = null; renderCode(); }
  if (el.dataset.knob && el.tagName === 'SELECT') put('/api/settings', { [el.dataset.knob]: el.value }).catch(err => toast(esc(err.message)));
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
  if (!SNAP || SNAP.mode !== 'step' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key !== 'ArrowRight' && e.key !== 'n' && e.key !== 'N') return;
  // Only typing and the controls → moves (a dropdown, a slider) keep the key; a checkbox or button doesn't need it
  const t = e.target, typing = t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && !['checkbox', 'radio', 'range', 'button'].includes(t.type));
  if (typing || ((t.tagName === 'SELECT' || t.type === 'range') && e.key === 'ArrowRight')) return;
  e.preventDefault();
  if (!SNAP.next || !SNAP.next.ready) { if (SNAP.next && SNAP.next.reason) toast(esc(SNAP.next.reason)); return; }
  post('/api/next').catch(err => toast(esc(err.message)));
});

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
  try { UI.panel = localStorage.getItem('tempo-panel') !== '0'; } catch (err) {}
  // ?sdk= in the link, else this browser's last choice, picks the SDK the code is shown in
  let saved = null;
  try { saved = localStorage.getItem('tempo-sdk'); } catch (err) {}
  const params = new URLSearchParams(location.search);
  SDK_ID = [params.get('sdk'), saved].find(id => id && ALL.sdks.some(s => s.id === id)) || ALL.default_sdk;
  // ?industry= in the link picks the Industry, so an instructor can share a link straight to it
  const asked = params.get('industry');
  let pending = asked && ALL.catalogs[asked] ? asked : null;
  useIndustry(pending || ALL.default);
  const es = new EventSource('/api/events');
  es.onmessage = ev => {
    SNAP = JSON.parse(ev.data);
    if (pending) {  // tell the server once, then follow whatever it shows
      const ask = pending;
      pending = null;
      if (SNAP.industry !== ask) { put('/api/industry', { industry: ask }).catch(err => toast(esc(err.message))); return; }
    }
    useIndustry(SNAP.industry);
    chooseFocus(); render();
  };
  setInterval(tick, 200);
}
boot();
