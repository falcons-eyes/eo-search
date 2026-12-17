import * as api from './api.js';
import { ApiError } from './api.js';
import { mockAsk, mockSearch, mockHealth } from './mock.js';
import { renderMarkdown } from './markdown.js';
import { t, detectLang, setLang, lang, applyStatic, formatDate, formatNumber } from './i18n.js';

// ---------------------------------------------------------------------------
// Config: web/config.js (generated at deploy) sets window.EO_CONFIG.apiBase.
// Empty apiBase or ?mock=1 → local fixtures.
// ---------------------------------------------------------------------------
const params = new URLSearchParams(location.search);
const API_BASE = normalizeBase((window.EO_CONFIG && window.EO_CONFIG.apiBase) || '');
const MOCK = params.get('mock') === '1' || !API_BASE;

function normalizeBase(raw) {
  if (typeof raw !== 'string' || !raw.trim()) return '';
  try {
    const u = new URL(raw.trim());
    const local = u.hostname === 'localhost';
    if (u.protocol !== 'https:' && !(u.protocol === 'http:' && local)) return '';
    return (u.origin + u.pathname).replace(/\/+$/, '');
  } catch {
    return '';
  }
}

const backend = MOCK
  ? { ask: (b, a, h, s) => mockAsk(a, h, s), search: (b, a, s) => mockSearch(a, s), health: () => mockHealth() }
  : { ask: api.ask, search: api.search, health: api.health };

const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
const YT_ID = /^[A-Za-z0-9_-]{11}$/;

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------
const state = {
  q: '',
  mode: 'ask', // 'ask' | 'search'
  channel: 'all', // 'all' | 'ko' | 'en'
  phase: 'idle', // idle | loading | streaming | done | empty | error
  sources: [],
  answer: '',
  error: null, // ApiError
  streamError: null, // message shown under a partial answer
  stopped: false,
  selected: null, // n
  playing: null, // n
};
let controller = null;
let runId = 0;

// ---------------------------------------------------------------------------
// DOM
// ---------------------------------------------------------------------------
const $ = (sel) => document.querySelector(sel);
const form = $('#search-form');
const input = $('#q');
const goBtn = $('#go');
const goLabel = goBtn.querySelector('.go-label');
const results = $('#results');
const statusEl = $('#status');

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of children) if (c !== null && c !== undefined && c !== false) node.append(c);
  return node;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
const ICONS = {
  play: ['M7 4.5v15l12-7.5z'],
  out: ['M14 4h6v6', 'M20 4l-9 9', 'M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'],
  close: ['M6 6l12 12', 'M18 6L6 18'],
  retry: ['M4 12a8 8 0 1 0 2.3-5.6', 'M4 4v5h5'],
};
function icon(name) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', `icon icon-${name}`);
  for (const d of ICONS[name]) {
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', d);
    svg.append(p);
  }
  return svg;
}

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------
function clock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${String(m).padStart(2, '0')}:${ss}`;
}
const range = (s) => `${clock(s.start)}–${clock(s.end)}`;
const channelLabel = (c) => (c === 'EO Korea' ? t('channelKo') : t('channelEn'));
const channelCode = (c) => (c === 'EO Korea' ? 'KR' : 'EN');

function watchUrl(s) {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(s.video_id)}&t=${Math.floor(s.start)}s`;
}
function embedUrl(s) {
  const p = new URLSearchParams({ start: String(Math.floor(s.start)), autoplay: '1', rel: '0', playsinline: '1', hl: lang() });
  return `https://www.youtube-nocookie.com/embed/${encodeURIComponent(s.video_id)}?${p}`;
}

function sanitizeSources(list) {
  const seen = new Set();
  const out = [];
  for (const raw of Array.isArray(list) ? list : []) {
    if (!raw || typeof raw !== 'object') continue;
    const n = Number.parseInt(raw.n, 10);
    if (!Number.isFinite(n) || n < 1 || seen.has(n)) continue;
    seen.add(n);
    const start = Math.max(0, Number(raw.start) || 0);
    const end = Math.max(start, Number(raw.end) || start);
    out.push({
      n,
      video_id: String(raw.video_id || ''),
      channel: raw.channel === 'EO Korea' ? 'EO Korea' : 'EO',
      title: String(raw.title || '').slice(0, 300),
      upload_date: String(raw.upload_date || ''),
      start,
      end,
      snippet: String(raw.snippet || '').slice(0, 600),
    });
  }
  return out;
}

const announce = (msg) => {
  statusEl.textContent = '';
  // Re-set on the next frame so identical messages are re-announced.
  requestAnimationFrame(() => { statusEl.textContent = msg; });
};

// ---------------------------------------------------------------------------
// Rendering
// ---------------------------------------------------------------------------
let answerBody = null;
let answerStatus = null;
let answerFrame = 0;

function render() {
  answerBody = null;
  answerStatus = null;
  results.replaceChildren();
  results.dataset.state = state.phase;
  results.dataset.mode = state.mode;
  document.body.classList.toggle('has-results', state.phase !== 'idle');

  if (state.phase === 'idle') {
    results.append(renderIdle());
    return;
  }
  if (state.phase === 'error') {
    results.append(renderNotice(state.error));
    return;
  }
  if (state.phase === 'empty') {
    results.append(renderNotice(null));
    return;
  }

  if (state.mode === 'ask') results.append(renderAnswerSlip());
  results.append(renderDrawer());
  if (state.mode === 'ask') paintAnswer();
}

function renderIdle() {
  return el('section', { class: 'slip idle', 'aria-labelledby': 'idle-h' },
    el('h2', { id: 'idle-h', class: 'idle-title', text: t('idleTitle') }),
    el('p', { class: 'idle-body', text: t('idleBody') }),
  );
}

function renderNotice(err) {
  let stamp; let title; let body;
  if (!err) {
    stamp = lang() === 'ko' ? '없음' : 'NONE';
    title = t('emptyTitle');
    body = t('emptyBody');
  } else if (err.kind === 'rate_limited') {
    stamp = '429';
    title = t('rateTitle');
    body = err.retryAfter ? t('rateBodySec', err.retryAfter) : t('rateBody');
  } else if (err.kind === 'bad_request') {
    stamp = lang() === 'ko' ? '확인' : 'CHECK';
    title = t('errorTitle');
    body = t('badRequest');
  } else {
    stamp = lang() === 'ko' ? '오류' : 'ERROR';
    title = t('errorTitle');
    body = t('errorBody');
  }
  const kind = !err ? 'empty' : err.kind;
  const slip = el('section', { class: `slip notice notice-${kind}`, role: err ? 'alert' : null, 'aria-labelledby': 'notice-h' },
    el('span', { class: 'stamp', 'aria-hidden': 'true', text: stamp }),
    el('h2', { id: 'notice-h', class: 'notice-title', text: title }),
    el('p', { class: 'notice-body', text: body }),
  );
  if (err) {
    slip.append(el('button', { type: 'button', class: 'btn-quiet', onclick: () => run() }, icon('retry'), el('span', { text: t('retry') })));
  } else {
    announce(title);
  }
  return slip;
}

function renderAnswerSlip() {
  const busy = state.phase === 'loading' || state.phase === 'streaming';
  answerStatus = el('p', { class: 'slip-status' });
  answerBody = el('div', { class: 'answer-body', 'aria-live': 'polite', 'aria-busy': busy ? 'true' : 'false' });
  return el('section', { class: 'slip answer', 'aria-labelledby': 'answer-h' },
    el('header', { class: 'slip-head' },
      el('h2', { id: 'answer-h', text: t('answer') }),
      answerStatus,
    ),
    answerBody,
    el('p', { class: 'slip-note', text: t('answerNote') }),
  );
}

function paintAnswer() {
  answerFrame = 0;
  if (!answerBody) return;
  const busy = state.phase === 'loading' || state.phase === 'streaming';
  answerBody.setAttribute('aria-busy', busy ? 'true' : 'false');
  results.classList.toggle('is-busy', busy);

  if (state.phase === 'loading') {
    answerStatus.textContent = t('findingSources');
    answerBody.replaceChildren(
      el('div', { class: 'skeleton-lines', 'aria-hidden': 'true' }, el('span'), el('span'), el('span'), el('span')),
    );
    return;
  }
  answerStatus.textContent = busy ? t('writing') : '';

  const byN = new Map(state.sources.map((s) => [s.n, s]));
  const frag = renderMarkdown(state.answer, (n) => {
    const s = byN.get(n);
    if (!s) return null;
    return el('a', {
      class: 'cite',
      href: `#src-${n}`,
      'data-n': n,
      title: t('citeTitle', n, s.title, range(s)),
      'aria-label': t('citeTitle', n, s.title, range(s)),
      text: String(n),
    });
  });
  if (busy) {
    // Caret rides at the end of the last block.
    const caret = el('span', { class: 'caret', 'aria-hidden': 'true' });
    const lastBlock = frag.lastChild;
    if (lastBlock && lastBlock.nodeType === 1) (lastBlock.tagName === 'UL' || lastBlock.tagName === 'OL' ? lastBlock.lastChild || lastBlock : lastBlock).append(caret);
    else frag.append(caret);
  }
  answerBody.replaceChildren(frag);

  if (state.streamError) answerBody.append(el('p', { class: 'answer-error', role: 'alert', text: state.streamError }));
  if (state.stopped) answerBody.append(el('p', { class: 'answer-stopped', text: t('stopped') }));
}

function scheduleAnswer() {
  if (answerFrame) return;
  answerFrame = requestAnimationFrame(paintAnswer);
}

function renderDrawer() {
  const loading = state.phase === 'loading';
  const count = state.sources.length;
  let heading;
  if (state.mode === 'ask') heading = loading ? t('sourcesBare') : t('sources', count);
  else heading = loading ? t('findingSources') : t('results', count);

  const head = el('div', { class: 'drawer-head' },
    el('h2', { id: 'drawer-h', text: heading }),
  );
  if (state.mode === 'search' && !loading) head.append(el('p', { class: 'drawer-q', text: `“${state.q}”` }));

  const list = el('ol', { class: 'cards', role: 'list' });
  if (loading) {
    for (let i = 0; i < 3; i += 1) list.append(el('li', { class: 'card-slot', 'aria-hidden': 'true' }, el('div', { class: 'card card-ghost' })));
  } else {
    state.sources.forEach((s, i) => list.append(renderCard(s, i)));
  }
  return el('section', { class: 'drawer', 'aria-labelledby': 'drawer-h', 'aria-busy': loading ? 'true' : 'false' }, head, list);
}

function renderCard(s, i) {
  const titleId = `card-${s.n}-title`;
  const playable = MOCK || YT_ID.test(s.video_id);
  const hit = el('button', {
    type: 'button',
    class: 'card-hit',
    'aria-label': playable ? t('playAria', s.title, range(s)) : s.title,
    'aria-describedby': `card-${s.n}-meta`,
    onclick: () => play(s.n),
  }, s.title);

  const card = el('article', { class: 'card', 'data-n': s.n, 'aria-labelledby': titleId },
    el('span', { class: 'card-tab', 'aria-hidden': 'true', text: String(s.n) }),
    el('p', { class: 'card-call' },
      el('span', { class: 'call-ch', text: `EO·${channelCode(s.channel)}` }),
      el('span', { class: 'call-time', text: range(s) }),
    ),
    el('div', { class: 'card-player', hidden: true }),
    el('h3', { class: 'card-title', id: titleId },
      el('span', { class: 'sr-only', text: `${s.n}. ` }),
      hit,
    ),
    el('p', { class: 'card-meta', id: `card-${s.n}-meta` },
      el('span', { text: channelLabel(s.channel) }),
      s.upload_date ? el('span', { text: formatDate(s.upload_date) }) : null,
    ),
    s.snippet ? el('p', { class: 'card-snippet', text: s.snippet }) : null,
    el('div', { class: 'card-foot' },
      playable ? el('span', { class: 'card-cue', 'aria-hidden': 'true' }, icon('play'), el('span', { text: t('play') })) : el('span'),
      YT_ID.test(s.video_id)
        ? el('a', { class: 'card-out', href: watchUrl(s), target: '_blank', rel: 'noopener noreferrer', 'aria-label': t('openYTAria', s.title) },
          el('span', { text: t('openYT') }), icon('out'))
        : null,
    ),
    el('span', { class: 'card-hole', 'aria-hidden': 'true' }),
  );
  card.style.setProperty('--i', String(i)); // CSSOM, allowed under style-src 'self'
  return el('li', { class: 'card-slot', id: `src-${s.n}` }, card);
}

function cardFor(n) {
  return results.querySelector(`.card[data-n="${Number(n)}"]`);
}

function select(n, { scroll = false, focus = false } = {}) {
  const card = cardFor(n);
  if (!card) return;
  for (const c of results.querySelectorAll('.card.is-selected')) c.classList.remove('is-selected');
  for (const c of results.querySelectorAll('.cite.is-active')) c.classList.remove('is-active');
  card.classList.add('is-selected');
  for (const c of results.querySelectorAll(`.cite[data-n="${Number(n)}"]`)) c.classList.add('is-active');
  state.selected = n;
  if (scroll) card.closest('.card-slot').scrollIntoView({ behavior: reducedMotion.matches ? 'auto' : 'smooth', block: 'center' });
  if (focus) card.querySelector('.card-hit').focus({ preventScroll: true });
  if (!reducedMotion.matches && scroll) {
    card.classList.remove('is-flash');
    void card.offsetWidth; // restart the pull animation
    card.classList.add('is-flash');
  }
}

function stopPlayer() {
  for (const c of results.querySelectorAll('.card.is-playing')) {
    c.classList.remove('is-playing');
    const slot = c.querySelector('.card-player');
    slot.replaceChildren();
    slot.hidden = true;
  }
  state.playing = null;
}

function play(n) {
  const s = state.sources.find((x) => x.n === n);
  const card = cardFor(n);
  if (!s || !card) return;
  if (state.playing === n) return;
  if (!MOCK && !YT_ID.test(s.video_id)) {
    select(n);
    return;
  }
  stopPlayer();
  select(n);
  const slot = card.querySelector('.card-player');
  const close = el('button', { type: 'button', class: 'player-close', 'aria-label': t('closePlayer'), onclick: () => {
    stopPlayer();
    card.querySelector('.card-hit').focus();
  } }, icon('close'));

  let screen;
  if (MOCK) {
    screen = el('div', { class: 'player-mock', role: 'img', 'aria-label': `${t('mockPlayer')}. ${t('mockPlayerSub', clock(s.start))}` },
      el('span', { class: 'mock-time', text: clock(s.start) }),
      el('span', { class: 'mock-title', text: t('mockPlayer') }),
      el('span', { class: 'mock-sub', text: t('mockPlayerSub', clock(s.start)) }),
    );
  } else {
    screen = el('iframe', {
      src: embedUrl(s),
      title: `${s.title} (${range(s)})`,
      allow: 'autoplay; encrypted-media; picture-in-picture; fullscreen',
      referrerpolicy: 'strict-origin-when-cross-origin',
      loading: 'eager',
    });
  }
  slot.replaceChildren(el('div', { class: 'player-frame' }, screen), close);
  slot.hidden = false;
  card.classList.add('is-playing');
  state.playing = n;
  announce(`${t('nowPlaying')}: ${s.title}, ${range(s)}`);
  if (!isInView(slot)) slot.scrollIntoView({ behavior: reducedMotion.matches ? 'auto' : 'smooth', block: 'nearest' });
}

function isInView(node) {
  const r = node.getBoundingClientRect();
  return r.top >= 0 && r.bottom <= window.innerHeight;
}

// Citation clicks (delegated; the answer body is re-rendered while streaming).
results.addEventListener('click', (e) => {
  const a = e.target.closest('a.cite');
  if (!a) return;
  e.preventDefault();
  select(Number(a.dataset.n), { scroll: true, focus: true });
});

// ---------------------------------------------------------------------------
// Running queries
// ---------------------------------------------------------------------------
const isBusy = () => state.phase === 'loading' || state.phase === 'streaming';

function setBusyUi() {
  const busy = isBusy();
  goBtn.classList.toggle('is-stop', busy);
  goLabel.textContent = busy ? t('stop') : t('submit');
  form.setAttribute('aria-busy', busy ? 'true' : 'false');
}

function syncUrl() {
  const p = new URLSearchParams();
  if (params.get('mock') === '1') p.set('mock', '1');
  if (params.get('lang')) p.set('lang', lang());
  if (state.q) p.set('q', state.q);
  if (state.mode === 'search') p.set('mode', 'search');
  if (state.channel !== 'all') p.set('ch', state.channel);
  const qs = p.toString();
  history.replaceState(null, '', qs ? `?${qs}` : location.pathname);
}

function stop() {
  if (!controller) return;
  state.stopped = true;
  controller.abort();
}

async function run() {
  const q = state.q.trim();
  if (!q) return;
  if (controller) controller.abort();
  controller = new AbortController();
  const { signal } = controller;
  const id = ++runId;
  const stale = () => id !== runId;

  Object.assign(state, { phase: 'loading', sources: [], answer: '', error: null, streamError: null, stopped: false, selected: null, playing: null });
  syncUrl();
  render();
  setBusyUi();
  announce(t('findingSources'));

  try {
    if (state.mode === 'search') {
      const list = sanitizeSources(await backend.search(API_BASE, { q, k: 10, channel: state.channel }, signal));
      if (stale()) return;
      state.sources = list;
      state.phase = list.length ? 'done' : 'empty';
      render();
      if (list.length) announce(t('srResults', list.length));
    } else {
      await backend.ask(API_BASE, { q, k: 8, channel: state.channel }, {
        onSources(list) {
          if (stale()) return;
          state.sources = sanitizeSources(list);
          state.phase = 'streaming';
          render();
          announce(t('writing'));
        },
        onToken(text) {
          if (stale()) return;
          if (state.phase === 'loading') { state.phase = 'streaming'; render(); }
          state.answer += text;
          scheduleAnswer();
        },
        onDone() {},
      }, signal);
      if (stale()) return;
      finishAsk();
    }
  } catch (err) {
    if (stale()) return;
    if (err && err.name === 'AbortError') {
      if (state.stopped) finishAsk();
      return;
    }
    const e = err instanceof ApiError ? err : new ApiError('network', String(err && err.message));
    if (state.mode === 'ask' && e.kind === 'stream' && (state.answer || state.sources.length)) {
      state.streamError = t('errorStream');
      finishAsk();
    } else {
      state.phase = 'error';
      state.error = e;
      render();
      announce(e.kind === 'rate_limited' ? t('rateTitle') : t('errorTitle'));
    }
  } finally {
    if (!stale()) {
      controller = null;
      setBusyUi();
    }
  }
}

function finishAsk() {
  if (state.mode === 'search') {
    state.phase = state.sources.length ? 'done' : 'empty';
    render();
    return;
  }
  if (!state.answer.trim() && !state.sources.length && !state.streamError && !state.stopped) {
    state.phase = 'empty';
    render();
    return;
  }
  if (state.phase === 'loading') {
    state.phase = 'done';
    render();
  } else {
    state.phase = 'done';
    results.dataset.state = 'done';
    if (answerFrame) cancelAnimationFrame(answerFrame);
    paintAnswer();
  }
  if (!state.stopped && !state.streamError) announce(t('srDone', state.sources.length));
}

// ---------------------------------------------------------------------------
// Controls
// ---------------------------------------------------------------------------
form.addEventListener('submit', (e) => {
  e.preventDefault();
  if (isBusy() && e.submitter === goBtn) {
    stop();
    return;
  }
  const q = input.value.trim();
  if (!q) {
    input.focus();
    return;
  }
  state.q = q.slice(0, 500);
  run();
});

input.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    form.requestSubmit();
  }
});

function autoGrow() {
  input.style.height = 'auto';
  input.style.height = `${Math.min(input.scrollHeight, 220)}px`;
}
input.addEventListener('input', autoGrow);

form.addEventListener('change', (e) => {
  const target = e.target;
  if (target.name === 'mode') state.mode = target.value === 'search' ? 'search' : 'ask';
  else if (target.name === 'channel') state.channel = ['ko', 'en'].includes(target.value) ? target.value : 'all';
  else return;
  if (state.q && state.phase !== 'idle') run();
  else syncUrl();
});

document.addEventListener('keydown', (e) => {
  if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
  const tag = document.activeElement && document.activeElement.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (document.activeElement && document.activeElement.isContentEditable)) return;
  e.preventDefault();
  input.focus();
});

function renderExamples() {
  const list = $('#examples-list');
  list.replaceChildren(...t('examples').map((q) => el('li', {},
    el('button', { type: 'button', class: 'example', onclick: () => {
      input.value = q;
      autoGrow();
      state.q = q;
      run();
    } }, q),
  )));
}

for (const btn of document.querySelectorAll('.lang-btn')) {
  btn.addEventListener('click', () => {
    setLang(btn.dataset.lang, true);
    applyLanguage();
    if (state.phase !== 'idle' && state.phase !== 'loading') {
      const playing = state.playing;
      render();
      if (state.selected) select(state.selected);
      if (playing) play(playing);
    }
    if (params.get('lang')) syncUrl();
  });
}

function applyLanguage() {
  applyStatic();
  for (const b of document.querySelectorAll('.lang-btn')) b.setAttribute('aria-pressed', String(b.dataset.lang === lang()));
  renderExamples();
  setBusyUi();
  renderStats();
  if (state.phase === 'idle') render();
}

let stats = null;
function renderStats() {
  const node = $('#stats');
  if (!stats || !stats.ok) { node.hidden = true; return; }
  node.textContent = t('stats', formatNumber(stats.videos || 0), formatNumber(stats.chunks || 0));
  node.hidden = false;
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
setLang(detectLang());
$('#mock-banner').hidden = !MOCK;
document.body.classList.toggle('is-mock', MOCK);

const initialMode = params.get('mode') === 'search' ? 'search' : 'ask';
const initialCh = ['ko', 'en'].includes(params.get('ch')) ? params.get('ch') : 'all';
state.mode = initialMode;
state.channel = initialCh;
form.querySelector(`input[name="mode"][value="${initialMode}"]`).checked = true;
form.querySelector(`input[name="channel"][value="${initialCh}"]`).checked = true;

applyLanguage();
render();

const initialQ = (params.get('q') || '').trim().slice(0, 500);
if (initialQ) {
  input.value = initialQ;
  autoGrow();
  state.q = initialQ;
  run();
}

backend.health(API_BASE).then((h) => { stats = h; renderStats(); }).catch(() => {});
