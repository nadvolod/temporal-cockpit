// Tempo's start screen: pick an Industry and an SDK, then Start opens the panel (docs/design/landing-mockups.html, A).
// Loaded before tempo.js, which calls showLanding(), updateLanding() and LANDING_STATE.
const LANDING_STATE = { industry: null, sdk: null, touched: false };

const TEMPORAL_MARK = `<svg viewBox="0 0 24 24" aria-hidden="true"><path fill="currentColor" d="M12 0c.9 6.4 4.6 10.6 12 12-7.4 1.4-11.1 5.6-12 12-.9-6.4-4.6-10.6-12-12C7.4 10.6 11.1 6.4 12 0z"/></svg>`;
// What Ziggy holds for each Industry, drawn around (0, 0)
const ZIGGY_PROPS = {
  ecommerce: `<g><path d="M-22 -6h44l-4 40h-36z" fill="#444ce7" stroke="#241f5c" stroke-width="3.5" stroke-linejoin="round"/><path d="M-10 -6v-8a10 10 0 0 1 20 0v8" fill="none" stroke="#241f5c" stroke-width="3.5" stroke-linecap="round"/><path d="M0 8l3 6 6 1-4.5 4 1 6-5.5-3-5.5 3 1-6-4.5-4 6-1z" fill="#59fdb0"/></g>`,
  finance: `<g stroke="#241f5c" stroke-width="3.5">${[24, 12, 0, -12].map(y => `<ellipse cx="0" cy="${y}" rx="22" ry="8" fill="#ffc857"/><path d="M-22 ${y}v-4M22 ${y}v-4"/>`).join('')}<ellipse cx="0" cy="-16" rx="22" ry="8" fill="#ffe08f"/><text x="0" y="-11.5" text-anchor="middle" font-size="12" font-weight="800" fill="#241f5c" stroke="none" font-family="sans-serif">$</text></g>`,
  travel: `<g transform="rotate(-12)"><rect x="-26" y="-14" width="52" height="34" rx="6" fill="#59fdb0" stroke="#241f5c" stroke-width="3.5"/><path d="M10 -14v34" stroke="#241f5c" stroke-width="2.5" stroke-dasharray="4 4"/><path d="M-17 4l10-3 6-9 3 1-3 8 8-2 2-4 2 1-1 6 5 1-1 2-5 0-3 5-2-1 1-4-8 2-4 7-3-1 3-7-9 2z" fill="#241f5c"/></g>`,
};

// Ziggy, drawn from the Temporal plush: a periwinkle bean, sparkly eyes, a "D" mouth, three claws a paw, the knot on the belly.
function ziggySVG(prop) {
  const dark = '#1d1b3a';
  const claws = (x, y, r) => `<g transform="translate(${x} ${y}) rotate(${r})" fill="${dark}"><path d="M-14 2l3-9 4 8z"/><path d="M-3 -1l3-9 4 8z"/><path d="M8 2l3-9 4 8z"/></g>`;
  return `<svg class="lp-zig" viewBox="0 0 290 300" role="img" aria-label="Ziggy, Temporal's tardigrade">
  <defs>
    <radialGradient id="zg-body" cx="38%" cy="26%" r="80%"><stop offset="0" stop-color="#ececfd"/><stop offset=".45" stop-color="#cfcef4"/><stop offset="1" stop-color="#a5a3dc"/></radialGradient>
    <radialGradient id="zg-paw" cx="40%" cy="30%" r="75%"><stop offset="0" stop-color="#e6e5fb"/><stop offset="1" stop-color="#b3b1e4"/></radialGradient>
  </defs>
  <ellipse cx="130" cy="284" rx="92" ry="10" fill="rgba(0,0,0,.22)"/>
  <ellipse cx="40" cy="206" rx="13" ry="18" fill="#b1afe2"/><ellipse cx="220" cy="206" rx="13" ry="18" fill="#b1afe2"/>
  <rect x="54" y="232" width="62" height="48" rx="22" fill="url(#zg-paw)"/><rect x="144" y="232" width="62" height="48" rx="22" fill="url(#zg-paw)"/>
  <g fill="${dark}">${[68, 85, 102, 158, 175, 192].map(x => `<ellipse cx="${x}" cy="276" rx="4.2" ry="3"/>`).join('')}</g>
  <path d="M130 22c60 0 92 30 92 86 0 34-8 46-6 70 3 38 6 62-2 82H46c-8-20-5-44-2-82 2-24-6-36-6-70 0-56 32-86 92-86z" fill="url(#zg-body)"/>
  <path d="M60 50q30-24 70-24" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="7" stroke-linecap="round"/>
  <g class="lp-eyes">
    <circle cx="90" cy="92" r="15" fill="${dark}" stroke="#7c7ab8" stroke-width="2.5"/><circle cx="170" cy="92" r="15" fill="${dark}" stroke="#7c7ab8" stroke-width="2.5"/>
    <circle cx="95" cy="86" r="6" fill="#fff"/><circle cx="175" cy="86" r="6" fill="#fff"/>
    <circle cx="85" cy="98" r="2.6" fill="#fff"/><circle cx="165" cy="98" r="2.6" fill="#fff"/>
  </g>
  <ellipse cx="74" cy="126" rx="10" ry="5.5" fill="#dddcf8" stroke="#3a3870" stroke-width="2"/><ellipse cx="186" cy="126" rx="10" ry="5.5" fill="#dddcf8" stroke="#3a3870" stroke-width="2"/>
  <path d="M113 114h34q0 28-17 28t-17-28z" fill="${dark}"/><path d="M117 116.5h26q-2 11-13 11t-13-11z" fill="#f6f6ff"/>
  <g fill="none" stroke="${dark}" stroke-width="3"><ellipse cx="130" cy="210" rx="8" ry="23" transform="rotate(8 130 210)"/><ellipse cx="130" cy="210" rx="26" ry="7.5"/></g>
  <g class="lp-prop"><g transform="translate(58 196)">${ZIGGY_PROPS[prop] || ''}</g></g>
  <ellipse cx="80" cy="172" rx="27" ry="23" transform="rotate(-18 80 172)" fill="url(#zg-paw)"/>
  ${claws(82, 156, -14)}
  <g class="lp-arm">
    <path d="M198 178q24-24 36-54" fill="none" stroke="#bdbbea" stroke-width="38" stroke-linecap="round"/>
    <path d="M240 114l28-88" stroke="${dark}" stroke-width="8" stroke-linecap="round"/><path d="M240 114l28-88" stroke="#fff" stroke-width="4" stroke-linecap="round"/>
    <circle cx="269" cy="23" r="6" fill="#59fdb0" stroke="${dark}" stroke-width="3"/>
    <ellipse cx="236" cy="122" rx="23" ry="20" transform="rotate(20 236 122)" fill="url(#zg-paw)"/>
    ${claws(236, 107, 14)}
  </g>
</svg>`;
}

function landingStatus() {
  if (!SNAP) return '<span class="lp-up wait"><i></i>Connecting…</span>';
  return SNAP.temporal_ok
    ? '<span class="lp-up"><i></i>Temporal is running</span>'
    : '<span class="lp-up down"><i></i>Temporal isn\'t running · <code>temporal server start-dev</code></span>';
}

function landingRadios(group) {
  const items = group === 'industry' ? [...ALL.industries].sort(byText('label')) : ALL.sdks;
  return items.map(it => {
    const on = LANDING_STATE[group] === it.id;
    const icon = group === 'industry' ? `<svg class="lp-ic" viewBox="-34 -34 68 68" aria-hidden="true">${ZIGGY_PROPS[it.id] || ''}</svg>` : '';
    return `<button type="button" role="radio" class="${group === 'industry' ? 'lp-card' : 'lp-chip'}" aria-checked="${on}" tabindex="${on ? 0 : -1}"
      data-lp="${group}" data-id="${esc(it.id)}">${icon}<b>${esc(it.label)}</b></button>`;
  }).join('');
}

function showLanding() {
  LANDING_STATE.industry = (SNAP && ALL.catalogs[SNAP.industry]) ? SNAP.industry : ALL.default;
  LANDING_STATE.sdk = SDK_ID;
  LANDING_STATE.touched = false;
  document.body.classList.add('on-landing');
  $('root').innerHTML = `<div class="landing">
    <header class="lp-top"><span class="lp-brand">${TEMPORAL_MARK}<span>Temporal</span><span class="lp-sep"></span><span class="lp-app">Tempo</span></span>
      <span id="lp-status">${landingStatus()}</span></header>
    <main class="lp-main">
      <div class="lp-copy">
        <h1>Feel the rhythm of durable execution.</h1>
        <p class="lp-lede">Pick a business and an SDK.</p>
        <fieldset><legend>Industry</legend><div class="lp-cards" role="radiogroup" aria-label="Industry" id="lp-industry"></div></fieldset>
        <fieldset><legend>SDK</legend><div class="lp-chips" role="radiogroup" aria-label="SDK" id="lp-sdk"></div></fieldset>
        <button type="button" class="lp-start" data-lp="start">Start the session →</button>
      </div>
      <div class="lp-stage" aria-hidden="true">
        <div class="lp-spot"></div><div class="lp-floor"></div>
        <div class="lp-notes"><span style="left:68%;top:22%;--dx:30px;--r:20deg">♪</span><span style="left:74%;top:28%;--dx:60px;--r:-10deg;animation-delay:.75s">♫</span><span style="left:70%;top:18%;--dx:-20px;--r:15deg;animation-delay:1.5s">●</span><span style="left:76%;top:24%;--dx:10px;--r:-25deg;animation-delay:2.25s">♪</span></div>
        <div id="lp-ziggy"></div>
        <div class="lp-stand"><div class="lp-sheet"><small>now playing in</small><b id="lp-sdkname"></b></div><div class="lp-pole"></div><div class="lp-base"></div></div>
      </div>
    </main>
    <footer class="lp-foot">Built with <span aria-label="love">♥</span> by <a href="https://github.com/nadvolod" target="_blank" rel="noopener">Nikolay Advolodkin</a>
      · <a href="https://github.com/nadvolod/temporal-cockpit" target="_blank" rel="noopener">Source code</a></footer>
  </div>`;
  paintLanding(false);
  const first = document.querySelector('.lp-card[aria-checked="true"]');
  if (first) first.focus({ preventScroll: true });
}

function paintLanding(hop) {
  $('lp-industry').innerHTML = landingRadios('industry');
  $('lp-sdk').innerHTML = landingRadios('sdk');
  $('lp-ziggy').innerHTML = ziggySVG(LANDING_STATE.industry);
  const sdk = ALL.sdks.find(s => s.id === LANDING_STATE.sdk);
  $('lp-sdkname').textContent = sdk ? sdk.label : '';
  if (hop) requestAnimationFrame(() => requestAnimationFrame(() => {
    const z = document.querySelector('.lp-zig');
    if (!z) return;
    z.classList.add('hop');
    setTimeout(() => z.classList.remove('hop'), 380);
  }));
}

// A new snapshot while the start screen shows: refresh the status, and follow the server's Industry until someone picks one.
function updateLanding() {
  const s = $('lp-status');
  if (s) s.innerHTML = landingStatus();
  if (!LANDING_STATE.touched && SNAP && ALL.catalogs[SNAP.industry] && SNAP.industry !== LANDING_STATE.industry) {
    LANDING_STATE.industry = SNAP.industry;
    paintLanding(false);
  }
}

function chooseOnLanding(group, id) {
  if (group === 'industry') LANDING_STATE.touched = true;
  const changed = LANDING_STATE[group] !== id;
  LANDING_STATE[group] = id;
  if (changed) paintLanding(group === 'industry');
  const el = document.querySelector(`[data-lp="${group}"][data-id="${CSS.escape(id)}"]`);
  if (el) el.focus({ preventScroll: true });
}

document.addEventListener('click', e => {
  if (!LANDING) return;
  const el = e.target.closest('[data-lp]');
  if (!el) return;
  if (el.dataset.lp === 'start') startFromLanding(LANDING_STATE.industry, LANDING_STATE.sdk);
  else chooseOnLanding(el.dataset.lp, el.dataset.id);
});
document.addEventListener('keydown', e => {
  if (!LANDING || e.metaKey || e.ctrlKey || e.altKey) return;
  const r = e.target.closest && e.target.closest('[role="radio"][data-lp]');
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (r && step) {
    e.preventDefault();
    const sibs = [...r.parentElement.querySelectorAll('[role="radio"]')];
    const next = sibs[(sibs.indexOf(r) + step + sibs.length) % sibs.length];
    chooseOnLanding(next.dataset.lp, next.dataset.id);
    return;
  }
  // Enter starts from anywhere but a button or link, which handle it themselves
  if (e.key === 'Enter' && !(e.target.closest && e.target.closest('button, a'))) {
    e.preventDefault();
    startFromLanding(LANDING_STATE.industry, LANDING_STATE.sdk);
  }
});
