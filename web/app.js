import { create as createApi, ApiError } from './api.js';
import { renderMarkdown } from './markdown.js';
import { t, detectLang, setLang, lang, applyStatic, formatNumber, formatDate, formatMonth } from './i18n.js';
import {
  $, $$, el, icon, clock, range, chCode, YT_ID, watchUrl, momentKey, sanitizeSources, sanitizeSource, sanitizeVideo,
  lineBadge, disc, metaLine, thumb, timeline, setMockThumbs, initLive, announce, toast, copyText, scrollBehavior, reducedMotion, langOf,
} from './dom.js';
import * as player from './player.js';
import { initSuggest } from './suggest.js';

// ---------------------------------------------------------------------------
// Config: web/config.js (generated at deploy) sets window.EO_CONFIG.apiBase.
// Empty apiBase, ?mock=1 or ?mock=v1 → local fixtures (mock.js).
// ---------------------------------------------------------------------------
const bootParams = new URLSearchParams(location.search);
const API_BASE = normalizeBase((window.EO_CONFIG && window.EO_CONFIG.apiBase) || '');
const MOCK_PARAM = ['1', 'v1'].includes(bootParams.get('mock')) ? bootParams.get('mock') : '';
const MOCK = !!MOCK_PARAM || !API_BASE;
const MOCK_V1 = MOCK_PARAM === 'v1';
const KEEP_LANG = bootParams.has('lang');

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

// mock.js is only fetched in sample mode.
const backend = MOCK ? (await import('./mock.js')).createMock({ v1: MOCK_V1 }) : createApi(API_BASE);

/** What the server can do. Everything v2 starts off and is switched on by /api/meta. */
const F = { v2: false, filters: false, browse: false, suggest: false, moments: false, group: false, share: false, history: false };
let META = null;
let HEALTH = null;

// ---------------------------------------------------------------------------
// DOM
// ---------------------------------------------------------------------------
const form = $('#search-form');
const input = $('#q');
const goBtn = $('#go');
const goLabel = $('#go .go-label');
const content = $('#content');
const selFrom = $('#from');
const selTo = $('#to');
const selSort = $('#sort');
const peek = $('#peek');
const keysDialog = $('#keys');

// ---------------------------------------------------------------------------
// Routing. Every view lives in the URL; back/forward restore from a cache so
// they never re-spend an LLM call.
// ---------------------------------------------------------------------------
const ID_RE = /^[A-Za-z0-9_-]{10,16}$/;
const VID_RE = /^[A-Za-z0-9_-]{6,32}$/;
const YEAR_RE = /^\d{4}$/;

function readRoute(search = location.search) {
  const p = new URLSearchParams(search);
  const r = {
    view: 'home', q: (p.get('q') || '').trim().slice(0, 500), a: '', v: '', t: 0, vq: '',
    mode: p.get('mode') === 'search' ? 'search' : 'ask',
    ch: ['ko', 'en'].includes(p.get('ch')) ? p.get('ch') : 'all',
    from: YEAR_RE.test(p.get('from') || '') ? p.get('from') : '',
    to: YEAR_RE.test(p.get('to') || '') ? p.get('to') : '',
    sort: ['newest', 'oldest'].includes(p.get('sort')) ? p.get('sort') : 'relevance',
  };
  const v = p.get('v') || '';
  const a = p.get('a') || '';
  if (VID_RE.test(v)) {
    r.view = 'video';
    r.v = v;
    r.t = Math.max(0, Number.parseInt(p.get('t') || '0', 10) || 0);
    r.vq = (p.get('vq') || '').trim().slice(0, 500);
  } else if (ID_RE.test(a)) {
    r.view = 'answer';
    r.a = a;
  } else if (r.q) {
    r.view = r.mode === 'search' ? 'search' : 'ask';
  }
  return r;
}

function buildUrl(r) {
  const p = new URLSearchParams();
  if (MOCK_PARAM) p.set('mock', MOCK_PARAM);
  if (KEEP_LANG) p.set('lang', lang());
  if (r.view === 'video') {
    p.set('v', r.v);
    if (r.t) p.set('t', String(Math.floor(r.t)));
    if (r.vq) p.set('vq', r.vq);
  } else if (r.view !== 'home') {
    if (r.q) p.set('q', r.q);
    if (r.view === 'search') p.set('mode', 'search');
    if (r.ch && r.ch !== 'all') p.set('ch', r.ch);
    if (r.from) p.set('from', r.from);
    if (r.to) p.set('to', r.to);
    if (r.view === 'search' && r.sort && r.sort !== 'relevance') p.set('sort', r.sort);
    if (r.a) p.set('a', r.a);
  }
  const qs = p.toString();
  return qs ? `?${qs}` : location.pathname;
}

const cache = new Map(); // location.search -> view snapshot
let currentKey = location.search;
let route = readRoute();
let snapshot = null; // the live state object of the current view

function remember() {
  if (!snapshot) return;
  cache.set(currentKey, snapshot);
  if (cache.size > 24) cache.delete(cache.keys().next().value);
}

function go(next, { replace = false, focus = 'none' } = {}) {
  remember();
  const url = buildUrl(next);
  if (replace) history.replaceState(null, '', url);
  else history.pushState(null, '', url);
  currentKey = location.search;
  if (!replace) cache.delete(currentKey); // an explicit navigation always runs fresh
  show(readRoute(), { focus });
}

/** Update the URL of the current view in place (e.g. answer_id arrived). */
function retitleUrl(next) {
  const old = currentKey;
  history.replaceState(null, '', buildUrl(next));
  currentKey = location.search;
  if (old !== currentKey) cache.delete(old);
  route = readRoute();
}

window.addEventListener('popstate', () => {
  remember();
  currentKey = location.search;
  show(readRoute(), { focus: 'content' });
});

// SPA links: <a data-nav href="?…">
document.addEventListener('click', (e) => {
  const a = e.target.closest('a[data-nav]');
  if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  e.preventDefault();
  go(readRoute(new URL(a.href).search), { focus: 'content' });
});

// ---------------------------------------------------------------------------
// View switching
// ---------------------------------------------------------------------------
const controllers = new Set();
function abortAll() {
  for (const c of controllers) c.abort();
  controllers.clear();
}
function newController() {
  const c = new AbortController();
  controllers.add(c);
  return c;
}

function show(r, { focus = 'none' } = {}) {
  abortAll();
  hidePeek();
  route = r;
  syncControls(r);
  document.body.dataset.view = r.view;
  const cached = cache.get(currentKey);
  snapshot = null;
  player.clearQueues();
  videoFocusPending = focus === 'content' && r.view === 'video';

  if (r.view === 'home') {
    player.stop();
    document.title = t('title');
    viewHome();
  } else if (r.view === 'ask' || r.view === 'answer') {
    if (cached && cached.kind === 'thread') {
      snapshot = cached;
      for (const turn of snapshot.turns) if (turn.phase === 'loading' || turn.phase === 'streaming') { turn.phase = turn.answer || turn.sources.length ? 'done' : 'error'; turn.stopped = true; if (!turn.error && turn.phase === 'error') turn.error = new ApiError('network'); }
      renderThread();
    } else if (r.view === 'answer') {
      loadShared(r);
    } else {
      startThread(r);
    }
  } else if (r.view === 'search') {
    if (cached && cached.kind === 'search') {
      snapshot = cached;
      renderSearch();
    } else {
      runSearch(r);
    }
  } else if (r.view === 'video') {
    viewVideo(r, cached && cached.kind === 'video' ? cached : null);
  }
  setBusyUi();
  if (focus === 'content') {
    // The video view focuses its title itself, once the real title is in.
    if (r.view !== 'video') {
      const h = content.querySelector('h1, h2');
      if (h) {
        h.setAttribute('tabindex', '-1');
        h.focus({ preventScroll: true });
      }
    }
    window.scrollTo({ top: 0, behavior: 'auto' });
  }
}

function syncControls(r) {
  if (r.view !== 'video') input.value = r.view === 'answer' ? (r.q || input.value) : r.q;
  const mode = r.view === 'search' ? 'search' : r.view === 'home' ? currentMode() : 'ask';
  form.querySelector(`input[name="mode"][value="${mode}"]`).checked = true;
  form.querySelector(`input[name="channel"][value="${r.ch}"]`).checked = true;
  selFrom.value = r.from;
  selTo.value = r.to;
  selSort.value = r.sort;
  reflectMode();
}

const currentMode = () => (form.querySelector('input[name="mode"]:checked') || {}).value === 'search' ? 'search' : 'ask';
const currentFilters = () => ({
  ch: (form.querySelector('input[name="channel"]:checked') || {}).value || 'all',
  from: F.filters ? selFrom.value : '',
  to: F.filters ? selTo.value : '',
  sort: F.filters ? selSort.value : 'relevance',
});

function reflectMode() {
  const mode = currentMode();
  document.body.dataset.mode = mode;
  input.setAttribute('placeholder', mode === 'search' ? t('placeholderSearch') : t('placeholder'));
  setBusyUi();
}

// ---------------------------------------------------------------------------
// Shared bits
// ---------------------------------------------------------------------------
function notice(err, { onRetry, compact = false } = {}) {
  let title; let body;
  if (!err) { title = t('emptyTitle'); body = t('emptyBody'); }
  else if (err.kind === 'rate_limited') { title = t('rateTitle'); body = err.retryAfter ? t('rateBodySec', err.retryAfter) : t('rateBody'); }
  else if (err.kind === 'bad_request') { title = t('errorTitle'); body = t('badRequest'); }
  else { title = t('errorTitle'); body = t('errorBody'); }
  const kind = !err ? 'empty' : err.kind === 'rate_limited' ? 'rate' : 'error';
  const box = el('div', { class: `notice notice-${kind}${compact ? ' is-compact' : ''}`, role: err ? 'alert' : null },
    el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: !err ? '0' : err.kind === 'rate_limited' ? '429' : '!' }),
    el('div', { class: 'notice-text' },
      el('p', { class: 'notice-title', text: title }),
      el('p', { class: 'notice-body', text: body }),
    ),
  );
  if (err && onRetry) box.append(el('button', { type: 'button', class: 'btn btn-quiet', onclick: onRetry }, icon('retry'), el('span', { text: t('retry') })));
  return box;
}

function filterChips(f) {
  const parts = [];
  if (f.ch && f.ch !== 'all') parts.push(lineBadge(f.ch === 'ko' ? 'EO Korea' : 'EO'));
  if (f.from || f.to) parts.push(el('span', { class: 'chip-range tnum', text: t('filterSummaryRange', f.from, f.to) }));
  return parts;
}

function videoHref(id, extra = {}) {
  return buildUrl({ view: 'video', v: id, t: extra.t || 0, vq: extra.vq || '' });
}

// ---------------------------------------------------------------------------
// HOME: examples live in the band; content holds the network map + latest videos.
// ---------------------------------------------------------------------------
let homeCtrl = null; // the latest-videos request of the current home render
function viewHome() {
  if (homeCtrl) { homeCtrl.abort(); homeCtrl = null; }
  const wrap = el('div', { class: 'home' });
  wrap.append(networkStrip());
  if (F.browse) wrap.append(latestSection());
  content.replaceChildren(wrap);
}

function networkStrip() {
  const sec = el('section', { class: 'network', 'aria-labelledby': 'network-h' },
    el('h2', { id: 'network-h', class: 'section-title', text: t('networkTitle') }),
  );
  const list = el('ol', { class: 'lines' });
  const channels = META && Array.isArray(META.channels) ? META.channels : null;
  if (channels && channels.length) {
    // One shared axis: Jan of the earliest year → end of the latest year.
    const ts = (d) => Date.parse(`${String(d).slice(0, 10)}T00:00:00Z`);
    const firsts = channels.map((c) => ts(c.first)).filter(Number.isFinite);
    const lasts = channels.map((c) => ts(c.last)).filter(Number.isFinite);
    const y0 = firsts.length ? new Date(Math.min(...firsts)).getUTCFullYear() : 2017;
    const y1 = lasts.length ? new Date(Math.max(...lasts)).getUTCFullYear() + 1 : new Date().getUTCFullYear() + 1;
    const a0 = Date.UTC(y0, 0, 1);
    const a1 = Date.UTC(y1, 0, 1);
    const pos = (d) => (Number.isFinite(ts(d)) ? Math.min(100, Math.max(0, ((ts(d) - a0) / (a1 - a0)) * 100)) : null);
    for (const c of channels.slice(0, 4)) {
      const name = c.code === 'ko' || c.name === 'EO Korea' ? 'EO Korea' : 'EO';
      const track = el('span', { class: 'line-track', 'aria-hidden': 'true' });
      const from = pos(c.first);
      const to = pos(c.last);
      if (from !== null && to !== null) {
        const run = el('span', { class: 'line-run' }, el('span', { class: 'line-term' }), el('span', { class: 'line-term' }));
        run.style.setProperty('--from', `${from}%`); // CSSOM
        run.style.setProperty('--to', `${to}%`);
        track.append(run);
      }
      list.append(el('li', { class: `line-row line-${chCode(name)}` },
        el('span', { class: 'line-name' }, el('span', { class: 'line-dot', 'aria-hidden': 'true' }), el('span', { text: name === 'EO Korea' ? t('channelKo') : t('channelEn') })),
        track,
        el('span', { class: 'line-facts' },
          el('span', { class: 'tnum line-count', text: t('networkVideos', formatNumber(Number(c.videos) || 0)) }),
          c.first && c.last ? el('span', { class: 'tnum line-span', text: t('networkRange', formatMonth(c.first), formatMonth(c.last)) }) : null,
        ),
      ));
    }
    const ticks = el('span', { class: 'line-ticks' });
    const span = y1 - y0;
    const every = span > 8 ? 2 : 1;
    for (let y = y0; y <= y1; y += 1) {
      const tick = el('span', { class: `line-tick${(y - y0) % every ? ' is-minor' : ''}`, text: (y - y0) % every ? '' : String(y) });
      tick.style.setProperty('--at', `${((y - y0) / span) * 100}%`);
      ticks.append(tick);
    }
    list.append(el('li', { class: 'line-row line-axis', 'aria-hidden': 'true' }, el('span'), ticks, el('span')));
    sec.append(list);
    const foot = [];
    if (META.videos && META.chunks) foot.push(t('networkTotal', formatNumber(META.videos), formatNumber(META.chunks)));
    if (META.indexed_at) foot.push(t('networkIndexed', formatDate(String(META.indexed_at).slice(0, 10))));
    if (foot.length) sec.append(el('p', { class: 'network-foot tnum', text: foot.join(' · ') }));
  } else if (HEALTH && HEALTH.ok) {
    sec.append(el('p', { class: 'network-foot tnum', text: t('stats', formatNumber(HEALTH.videos || 0), formatNumber(HEALTH.chunks || 0)) }));
  } else {
    return el('span', { hidden: true });
  }
  return sec;
}

const home = { items: [], total: 0, key: '' };
function latestSection() {
  const f = currentFilters();
  const key = `${f.ch}|${f.from}|${f.to}`;
  const sec = el('section', { class: 'latest', 'aria-labelledby': 'latest-h' });
  const head = el('div', { class: 'section-head' },
    el('h2', { id: 'latest-h', class: 'section-title', text: t('latestTitle') }),
  );
  const count = el('p', { class: 'section-aside tnum' });
  head.append(count);
  const grid = el('ul', { class: 'vgrid', role: 'list' });
  const more = el('button', { type: 'button', class: 'btn btn-line', hidden: true }, el('span', { text: t('moreVideos') }));
  sec.append(head, grid, el('div', { class: 'more-row' }, more));

  const paint = (fromIndex = 0) => {
    if (fromIndex === 0) grid.replaceChildren();
    home.items.slice(fromIndex).forEach((v) => grid.append(videoCard(v)));
    count.textContent = home.total ? t('videosTotal', formatNumber(home.total)) : '';
    more.hidden = home.items.length >= home.total;
  };
  let busy = false; // per section: a newer render never waits on an older one
  const load = async (append) => {
    if (busy) return;
    busy = true;
    if (homeCtrl) homeCtrl.abort(); // an older section's request must not land here
    const ctrl = newController();
    homeCtrl = ctrl;
    more.setAttribute('aria-disabled', 'true');
    more.firstChild.textContent = t('loading');
    if (!append) grid.replaceChildren(...Array.from({ length: 8 }, () => el('li', { class: 'vcard is-ghost', 'aria-hidden': 'true' }, el('span', { class: 'thumb' }), el('span', { class: 'ghost-line' }), el('span', { class: 'ghost-line short' }))));
    const base = append ? home.items : [];
    try {
      const body = await backend.videos({ channel: f.ch, from: f.from, to: f.to, sort: 'newest', limit: 12, offset: base.length }, ctrl.signal);
      if (ctrl.signal.aborted) return;
      const items = (Array.isArray(body && body.items) ? body.items : []).map(sanitizeVideo).filter(Boolean);
      const start = base.length;
      home.items = base.concat(items);
      home.total = Number(body && body.total) || home.items.length;
      home.key = key;
      paint(start);
      if (append && items.length) {
        announce(t('srMoreLoaded', items.length));
        const first = grid.children[start];
        if (first) first.querySelector('a').focus();
      }
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      sec.hidden = true; // browse is optional: hide it quietly on failure
    } finally {
      busy = false;
      more.removeAttribute('aria-disabled');
      more.firstChild.textContent = t('moreVideos');
      controllers.delete(ctrl);
      if (homeCtrl === ctrl) homeCtrl = null;
    }
  };
  more.addEventListener('click', () => load(true));
  if (home.key === key && home.items.length) paint(0);
  else load(false);
  return sec;
}

function videoCard(v) {
  return el('li', { class: 'vcard' },
    el('a', { class: 'vcard-hit', href: videoHref(v.video_id), 'data-nav': true },
      thumb(v),
      el('span', { class: 'vcard-title', lang: langOf(v.channel), text: v.title }),
      el('span', { class: 'vcard-meta' }, metaLine(lineBadge(v.channel), formatDate(v.upload_date))),
    ),
  );
}

// ---------------------------------------------------------------------------
// ASK: a thread of turns. Each turn = question, streamed answer, cited route,
// follow-up suggestions. The rail plays the cited moments.
// ---------------------------------------------------------------------------
let turnSeq = 0;
const refs = new Map(); // turn.id -> DOM refs

function newTurn(q, f) {
  turnSeq += 1;
  return {
    id: `t${turnSeq}`, q, f: { ch: f.ch, from: f.from, to: f.to },
    phase: 'loading', sources: [], answer: '', followups: [], answer_id: '', search_q: '',
    error: null, streamError: '', stopped: false, shared: false, created_at: '',
  };
}

function startThread(r) {
  snapshot = { kind: 'thread', turns: [] };
  const turn = newTurn(r.q, r);
  snapshot.turns.push(turn);
  document.title = `${r.q} · eo-search`;
  renderThread();
  askTurn(turn);
}

async function loadShared(r) {
  snapshot = { kind: 'thread', turns: [] };
  const turn = newTurn(r.q || '…', r);
  turn.shared = true;
  snapshot.turns.push(turn);
  renderThread();
  await fetchShared(turn, r);
}

// Always ask the server, even when /api/meta was slow or missing: a v1 server
// answers 404 and the "missing" notice explains it.
async function fetchShared(turn, r) {
  const ctrl = newController();
  turn.phase = 'loading';
  paintTurn(turn);
  try {
    const body = await backend.answer(r.a, ctrl.signal);
    if (!body || typeof body !== 'object') throw new ApiError('not_found');
    Object.assign(turn, {
      q: String(body.q || r.q || '').slice(0, 500),
      f: { ch: ['ko', 'en'].includes(body.channel) ? body.channel : 'all', from: body.from ? String(body.from).slice(0, 4) : '', to: body.to ? String(body.to).slice(0, 4) : '' },
      sources: sanitizeSources(body.sources),
      answer: String(body.answer || ''),
      followups: (Array.isArray(body.followups) ? body.followups : []).filter((x) => typeof x === 'string').slice(0, 3),
      answer_id: r.a,
      created_at: String(body.created_at || ''),
      phase: 'done',
      reload: false,
    });
    input.value = turn.q;
    document.title = `${turn.q} · eo-search`;
    renderThread();
    announce(t('srDone', turn.sources.length));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (err instanceof ApiError && (err.kind === 'rate_limited' || err.kind === 'network' || (err.kind === 'http' && err.status >= 500))) {
      turn.phase = 'error';
      turn.error = err;
      turn.reload = true;
    } else {
      turn.phase = 'missing';
    }
    paintTurn(turn);
  } finally {
    controllers.delete(ctrl);
  }
}

/**
 * v2 follow-up context: the stored answers of the turns *before* this one,
 * by id only (the server never takes answer text from the client). Turns
 * whose answer was not saved (answer_id null) are skipped.
 */
function historyFor(turn) {
  if (!F.history || !snapshot) return null;
  const i = snapshot.turns.indexOf(turn);
  const before = snapshot.turns.slice(0, i < 0 ? snapshot.turns.length : i);
  const ids = before.filter((x) => x.phase === 'done' && x.answer_id).map((x) => ({ answer_id: x.answer_id }));
  return ids.length ? ids.slice(-2) : null;
}

let askCtrl = null;
let askRef = null; // the turn askCtrl belongs to
async function askTurn(turn) {
  if (askCtrl) {
    // Another turn is still streaming (e.g. "retry" on an earlier turn): stop
    // it cleanly so it settles as "stopped" instead of hanging mid-stream.
    if (askRef && askRef !== turn) askRef.stopped = true;
    askCtrl.abort();
  }
  const ctrl = newController();
  askCtrl = ctrl;
  askRef = turn;
  const { signal } = ctrl;
  const stale = () => signal.aborted && !turn.stopped;
  Object.assign(turn, { phase: 'loading', sources: [], answer: '', followups: [], answer_id: '', search_q: '', error: null, streamError: '', stopped: false });
  paintTurn(turn);
  setBusyUi();
  announce(t('findingSources'));
  const history = historyFor(turn);
  try {
    await backend.ask({ q: turn.q, k: 8, channel: turn.f.ch, from: F.filters ? turn.f.from : '', to: F.filters ? turn.f.to : '', history }, {
      onMeta(m) {
        if (stale()) return;
        // meta.answer_id is provisional; only `done` decides whether the answer was saved.
        if (typeof m.search_q === 'string') turn.search_q = m.search_q.slice(0, 300);
      },
      onSources(list) {
        if (stale()) return;
        turn.sources = sanitizeSources(list);
        turn.phase = 'streaming';
        paintTurn(turn);
        player.defineQueue(`turn-${turn.id}`, turn.sources);
        if (!player.isPlaying()) player.cue(`turn-${turn.id}`);
        announce(t('writing'));
      },
      onToken(text) {
        if (stale()) return;
        if (turn.phase === 'loading') { turn.phase = 'streaming'; paintTurn(turn); }
        turn.answer += text;
        scheduleAnswer(turn);
      },
      onFollowups(qs) {
        if (stale()) return;
        turn.followups = qs.filter((x) => typeof x === 'string' && x.trim()).map((x) => x.trim().slice(0, 200)).slice(0, 3);
      },
      onDone(d) {
        if (stale()) return;
        turn.answer_id = d && typeof d.answer_id === 'string' && ID_RE.test(d.answer_id) ? d.answer_id : '';
      },
    }, signal);
    if (signal.aborted && !turn.stopped) return;
    finishTurn(turn);
  } catch (err) {
    if (err && err.name === 'AbortError') {
      if (turn.stopped) { turn.answer_id = ''; finishTurn(turn); }
      return;
    }
    if (stale()) return;
    const e = err instanceof ApiError ? err : new ApiError('network', String(err && err.message));
    turn.answer_id = ''; // nothing after an error is a saved answer
    if ((e.kind === 'stream' || e.kind === 'network') && (turn.answer || turn.sources.length)) {
      // Keep what already arrived and say the rest is missing.
      turn.streamError = e.code === 'llm_unavailable' ? t('errorLlm') : t('errorStream');
      finishTurn(turn);
    } else {
      turn.phase = 'error';
      turn.error = e;
      paintTurn(turn);
      announce(e.kind === 'rate_limited' ? t('rateTitle') : t('errorTitle'));
    }
  } finally {
    controllers.delete(ctrl);
    if (askCtrl === ctrl) { askCtrl = null; askRef = null; }
    setBusyUi();
  }
}

function finishTurn(turn) {
  if (!turn.answer.trim() && !turn.sources.length && !turn.streamError && !turn.stopped) {
    turn.phase = 'empty';
    paintTurn(turn);
    announce(t('emptyTitle'));
    return;
  }
  turn.phase = 'done';
  paintTurn(turn);
  if (!turn.stopped && !turn.streamError) announce(t('srDone', turn.sources.length));
  else if (turn.streamError) announce(turn.streamError);
  // Make the URL a permalink only when `done` said the answer was stored.
  const last = snapshot && snapshot.turns[snapshot.turns.length - 1] === turn;
  if (last && turn.answer_id && F.share && !turn.stopped && !turn.streamError && route.view !== 'video') {
    retitleUrl({ view: 'ask', q: turn.q, ch: turn.f.ch, from: turn.f.from, to: turn.f.to, a: turn.answer_id });
  }
}

function stopAsk() {
  if (!askRef || !askCtrl) return;
  askRef.stopped = true;
  askCtrl.abort();
}

const isAsking = () => !!askCtrl;

function renderThread() {
  refs.clear();
  const thread = el('div', { class: 'thread' });
  snapshot.turns.forEach((turn) => thread.append(turnShell(turn)));
  thread.append(composer());
  content.replaceChildren(thread);
  snapshot.turns.forEach((turn) => {
    paintTurn(turn);
    if (turn.sources.length) player.defineQueue(`turn-${turn.id}`, turn.sources);
  });
  const last = snapshot.turns[snapshot.turns.length - 1];
  if (last && last.sources.length && !player.isPlaying()) player.cue(`turn-${last.id}`);
  player.refresh();
}

function turnShell(turn) {
  const root = el('article', { class: 'turn', id: `turn-${turn.id}`, 'aria-labelledby': `turn-${turn.id}-q` });
  const r = {
    root,
    q: el('h2', { class: 'turn-q', id: `turn-${turn.id}-q` }),
    meta: el('p', { class: 'turn-meta' }),
    status: el('p', { class: 'turn-status', 'aria-hidden': 'true' }),
    body: el('div', { class: 'answer-body', 'aria-busy': 'false' }),
    note: el('p', { class: 'answer-note', text: t('answerNote') }),
    actions: el('div', { class: 'turn-actions' }),
    route: el('section', { class: 'route', 'aria-labelledby': `turn-${turn.id}-route` }),
    follow: el('nav', { class: 'followups', 'aria-labelledby': `turn-${turn.id}-fu` }),
    frame: 0,
  };
  refs.set(turn.id, r);
  root.append(
    el('header', { class: 'turn-head' }, r.q, r.meta),
    el('div', { class: 'answer' }, r.status, r.body, r.note, r.actions),
    r.route,
    r.follow,
  );
  return root;
}

function paintTurn(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  r.q.textContent = turn.q;
  const meta = [];
  if (turn.shared) meta.push(el('span', { class: 'chip-shared', text: turn.created_at ? t('sharedAt', formatDate(turn.created_at.slice(0, 10))) : t('sharedAnswer') }));
  meta.push(...filterChips(turn.f));
  if (turn.search_q && turn.search_q !== turn.q) meta.push(el('span', { class: 'chip-rewrite', text: t('searchedAs', turn.search_q) }));
  r.meta.replaceChildren(...meta.map((m, i) => [i ? el('span', { class: 'sep', 'aria-hidden': 'true', text: '·' }) : null, m]).flat().filter(Boolean));
  r.meta.hidden = !meta.length;
  r.root.dataset.phase = turn.phase;

  const answerBox = r.body.parentElement;
  answerBox.hidden = false;
  r.note.hidden = true;
  r.actions.replaceChildren();
  r.follow.replaceChildren();
  r.follow.hidden = true;

  if (turn.phase === 'missing') {
    clearRoute(r);
    r.status.textContent = '';
    r.body.replaceChildren(el('div', { class: 'notice notice-error', role: 'alert' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '?' }),
      el('div', { class: 'notice-text' },
        el('p', { class: 'notice-title', text: t('sharedMissing') }),
        el('p', { class: 'notice-body', text: t('sharedMissingBody') }),
      ),
      route.q ? el('button', { type: 'button', class: 'btn btn-quiet', onclick: () => go({ ...route, view: 'ask', a: '' }) }, icon('retry'), el('span', { text: t('askAgain') })) : null,
    ));
    r.q.textContent = route.q || t('sharedAnswer');
    return;
  }
  if (turn.phase === 'error') {
    clearRoute(r);
    r.status.textContent = '';
    r.body.replaceChildren(notice(turn.error, { onRetry: () => (turn.reload ? fetchShared(turn, route) : askTurn(turn)) }));
    return;
  }
  if (turn.phase === 'empty') {
    clearRoute(r);
    r.status.textContent = '';
    r.body.replaceChildren(notice(null));
    return;
  }

  paintAnswer(turn);
  paintRoute(turn);
  if (turn.phase === 'done') {
    r.note.hidden = !turn.answer.trim();
    paintActions(turn);
    paintFollowups(turn);
  }
}

/** Remember which citation had focus so a repaint can hand it back. */
function focusMark(box) {
  const a = document.activeElement;
  if (!a || !box.contains(a)) return null;
  const all = Array.from(box.querySelectorAll('.cite, button, a[href]'));
  return { index: all.indexOf(a), cls: a.className };
}
function focusRestore(box, mark) {
  if (!mark || mark.index < 0) return;
  const all = Array.from(box.querySelectorAll('.cite, button, a[href]'));
  const node = all[mark.index];
  if (node) node.focus({ preventScroll: true });
}

function paintAnswer(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  r.frame = 0;
  const busy = turn.phase === 'loading' || turn.phase === 'streaming';
  r.body.setAttribute('aria-busy', busy ? 'true' : 'false');
  r.root.classList.toggle('is-busy', busy);
  if (turn.phase === 'loading') {
    r.status.textContent = t('findingSources');
    r.body.replaceChildren(el('div', { class: 'skeleton', 'aria-hidden': 'true' }, el('span'), el('span'), el('span'), el('span')));
    return;
  }
  r.status.textContent = busy ? t('writing') : '';
  const byN = new Map(turn.sources.map((s) => [s.n, s]));
  const frag = renderMarkdown(turn.answer, (n) => {
    const s = byN.get(n);
    if (!s) return null;
    // A button: it plays the moment (the preview shows on hover/focus).
    return el('button', {
      type: 'button',
      class: `cite line-${chCode(s.channel)}`,
      'data-play-key': momentKey(s),
      'data-queue': `turn-${turn.id}`,
      'data-turn': turn.id,
      'data-n': n,
    },
    el('span', { class: 'sr-only', text: `${t('citeWord')} ` }),
    String(n),
    el('span', { class: 'sr-only', lang: langOf(s.channel), text: `: ${s.title} (${range(s)})` }));
  });
  if (busy) {
    const caret = el('span', { class: 'caret', 'aria-hidden': 'true' });
    const lastBlock = frag.lastChild;
    if (lastBlock && lastBlock.nodeType === 1) (lastBlock.tagName === 'UL' || lastBlock.tagName === 'OL' ? lastBlock.lastChild || lastBlock : lastBlock).append(caret);
    else frag.append(caret);
  }
  const mark = focusMark(r.body);
  const peeked = peekFor && r.body.contains(peekFor);
  r.body.replaceChildren(frag);
  if (turn.streamError && !busy) {
    r.body.append(el('div', { class: 'notice notice-error is-compact', role: 'alert' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '!' }),
      el('div', { class: 'notice-text' }, el('p', { class: 'notice-title', text: turn.streamError })),
      el('button', { type: 'button', class: 'btn btn-quiet', onclick: () => askTurn(turn) }, icon('retry'), el('span', { text: t('retry') })),
    ));
  }
  if (turn.stopped) r.body.append(el('p', { class: 'answer-stopped', text: t('stopped') }));
  focusRestore(r.body, mark);
  if (peeked) {
    const again = document.activeElement && document.activeElement.closest && document.activeElement.closest('.cite');
    if (again && r.body.contains(again)) peekFor = again;
    else hidePeek();
  }
  player.refresh();
}

function scheduleAnswer(turn) {
  const r = refs.get(turn.id);
  if (!r || r.frame) return;
  r.frame = requestAnimationFrame(() => paintAnswer(turn));
}

function clearRoute(r) {
  r.route.replaceChildren();
  r.route.hidden = true;
  r.routeFor = null;
}

/** The cited route is built once per source list, then only its heading changes. */
function paintRoute(turn) {
  const r = refs.get(turn.id);
  if (!turn.sources.length) { clearRoute(r); return; }
  const title = turn.phase === 'loading' ? t('sourcesBare') : t('sourcesTitle', turn.sources.length);
  if (r.routeFor === turn.sources && r.routeLang === lang()) {
    const h = r.route.querySelector('.route-title');
    if (h && h.textContent !== title) h.textContent = title;
    return;
  }
  r.routeFor = turn.sources;
  r.routeLang = lang();
  r.route.hidden = false;
  const hid = `turn-${turn.id}-route`;
  const list = el('ol', { class: 'stations', role: 'list' });
  for (const s of turn.sources) {
    const out = YT_ID.test(s.video_id) && !MOCK;
    const lg = langOf(s.channel);
    list.append(el('li', { class: `station line-${chCode(s.channel)}`, id: `turn-${turn.id}-src-${s.n}` },
      el('button', { type: 'button', class: 'station-hit', 'data-play-key': momentKey(s), 'data-queue': `turn-${turn.id}` },
        el('span', { class: 'sr-only', text: `${t('play')} ${s.n}: ` }),
        disc(s.n, s.channel),
        el('span', { class: 'station-body' },
          el('span', { class: 'station-title', lang: lg, text: s.title }),
          el('span', { class: 'station-meta' }, metaLine(lineBadge(s.channel), formatDate(s.upload_date), el('span', { class: 'tnum station-time', text: range(s) }))),
        ),
      ),
      s.snippet ? el('p', { class: 'station-snippet', lang: lg, text: s.snippet }) : null,
      el('p', { class: 'station-links' },
        F.v2 ? el('a', { href: videoHref(s.video_id, { t: s.start, vq: turn.search_q || turn.q }), 'data-nav': true, class: 'text-link' }, el('span', { text: t('videoPage') })) : null,
        out ? el('a', { href: watchUrl(s.video_id, s.start), target: '_blank', rel: 'noopener noreferrer', class: 'text-link', 'aria-label': t('openYTAria', s.title) }, el('span', { text: t('openYT') }), icon('out')) : null,
      ),
    ));
  }
  const mark = focusMark(r.route);
  r.route.replaceChildren(
    el('h3', { class: 'route-title', id: hid, text: title }),
    list,
  );
  focusRestore(r.route, mark);
}

function paintActions(turn) {
  const r = refs.get(turn.id);
  if (!turn.answer.trim()) return;
  if (F.share && turn.answer_id && !turn.stopped && !turn.streamError) {
    r.actions.append(el('button', { type: 'button', class: 'btn btn-quiet', onclick: async () => {
      const ok = await copyText(permalink(turn.answer_id));
      toast(ok ? t('copiedLink') : t('copyFailed'));
    } }, icon('link'), el('span', { text: t('copyLink') })));
  }
  r.actions.append(el('button', { type: 'button', class: 'btn btn-quiet', onclick: async () => {
    const ok = await copyText(answerAsText(turn));
    toast(ok ? t('copiedText') : t('copyFailed'));
  } }, icon('copy'), el('span', { text: t('copyText') })));
}

function permalink(id) {
  const p = new URLSearchParams();
  if (MOCK_PARAM) p.set('mock', MOCK_PARAM);
  p.set('a', id);
  return `${location.origin}${location.pathname}?${p}`;
}

function answerAsText(turn) {
  const lines = [`Q. ${turn.q}`, '', turn.answer.trim(), ''];
  if (turn.sources.length) {
    lines.push(`${t('sourcesBare')}:`);
    for (const s of turn.sources) lines.push(`[${s.n}] ${s.title} (${s.channel}, ${s.upload_date}) ${clock(s.start)} ${YT_ID.test(s.video_id) ? watchUrl(s.video_id, s.start) : ''}`.trim());
  }
  if (F.share && turn.answer_id) lines.push('', permalink(turn.answer_id));
  return lines.join('\n');
}

function paintFollowups(turn) {
  const r = refs.get(turn.id);
  const last = snapshot.turns[snapshot.turns.length - 1] === turn;
  if (!last || !turn.followups.length) return;
  r.follow.hidden = false;
  r.follow.append(
    el('h3', { class: 'follow-title', id: `turn-${turn.id}-fu`, text: t('followupsTitle') }),
    el('ul', { class: 'follow-list', role: 'list' }, ...turn.followups.map((q) => el('li', {},
      el('button', { type: 'button', class: 'follow-chip', onclick: () => askFollowup(q) }, icon('follow'), el('span', { text: q })),
    ))),
  );
}

function composer() {
  const field = el('input', {
    id: 'followup', type: 'text', maxlength: '500', autocomplete: 'off', class: 'composer-input',
    placeholder: t('followupPlaceholder'),
  });
  const f = el('form', { class: 'composer', novalidate: true, 'aria-label': t('followupLabel') },
    el('label', { class: 'sr-only', for: 'followup', text: t('followupLabel') }),
    el('span', { class: 'composer-mark', 'aria-hidden': 'true' }, icon('follow')),
    field,
    el('button', { type: 'submit', class: 'btn btn-ink composer-go' }, el('span', { text: t('followupSubmit') })),
  );
  f.addEventListener('submit', (e) => {
    e.preventDefault();
    const q = field.value.trim();
    if (!q) { field.focus(); return; }
    if (isAsking()) return;
    field.value = '';
    askFollowup(q);
  });
  const row = el('div', { class: 'composer-row' }, f,
    el('button', { type: 'button', class: 'btn btn-line', onclick: () => { input.value = ''; go({ view: 'home', ch: route.ch, from: route.from, to: route.to }, { focus: 'none' }); input.focus(); } }, icon('plus'), el('span', { text: t('newThread') })),
  );
  return row;
}

function askFollowup(q) {
  if (!snapshot || snapshot.kind !== 'thread' || isAsking()) return;
  const turn = newTurn(q.slice(0, 500), currentFilters());
  snapshot.turns.push(turn);
  // Rebuild so only the newest turn offers follow-up chips.
  renderThread();
  const r = refs.get(turn.id);
  if (r) {
    r.root.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
    r.q.setAttribute('tabindex', '-1');
    r.q.focus({ preventScroll: true });
  }
  document.title = `${q} · eo-search`;
  askTurn(turn);
}

// ---------------------------------------------------------------------------
// SEARCH: moments grouped by video (v2) or a flat list (v1), with "more".
// ---------------------------------------------------------------------------
async function runSearch(r, { append = false } = {}) {
  if (!append) {
    snapshot = {
      kind: 'search', q: r.q, f: { ch: r.ch, from: r.from, to: r.to, sort: r.sort },
      grouped: F.group, groups: [], results: [], hasMore: false, offset: 0, phase: 'loading', error: null, extra: {},
    };
    document.title = `${r.q} · eo-search`;
    renderSearch();
  }
  const s = snapshot;
  const k = s.grouped ? 8 : 10;
  const offset = append ? s.offset + k : 0;
  if (offset > MAX_OFFSET) { s.hasMore = false; renderSearchMore(); return; }
  const ctrl = newController();
  s.loadingMore = append;
  if (append) renderSearchMore();
  else announce(t('findingSources'));
  try {
    const body = await backend.search({
      q: s.q, k, offset: F.v2 ? offset : 0, channel: s.f.ch,
      from: F.filters ? s.f.from : '', to: F.filters ? s.f.to : '', sort: F.filters ? s.f.sort : '', group: s.grouped ? 'video' : '',
    }, ctrl.signal);
    if (snapshot !== s) return;
    let added = 0;
    if (s.grouped && Array.isArray(body.groups)) {
      const groups = body.groups.map((g) => {
        const video = sanitizeVideo(g && g.video);
        if (!video) return null;
        return { video, moments: sanitizeSources(g.moments).map((m) => ({ ...m, duration: m.duration || video.duration })) };
      }).filter(Boolean);
      const known = new Set(s.groups.map((g) => g.video.video_id));
      const fresh = groups.filter((g) => !known.has(g.video.video_id));
      s.groups = append ? s.groups.concat(fresh) : fresh;
      added = fresh.length;
    } else {
      s.grouped = false;
      const list = (Array.isArray(body.results) ? body.results : []).map((x, i) => sanitizeSource(x, offset + i + 1)).filter(Boolean);
      const known = new Set(s.results.map(momentKey));
      const fresh = list.filter((m) => !known.has(momentKey(m)));
      s.results = append ? s.results.concat(fresh) : fresh;
      added = fresh.length;
    }
    s.offset = offset;
    // The server pages up to offset 50; never offer a page past that.
    s.hasMore = F.v2 && body.has_more === true && added > 0 && offset + k <= MAX_OFFSET;
    const total = s.grouped ? s.groups.length : s.results.length;
    s.phase = total ? 'done' : 'empty';
    s.loadingMore = false;
    if (append) {
      appendSearch(added);
      announce(t('srMoreLoaded', added));
    } else {
      renderSearch();
      if (!total) announce(t('emptyTitle'));
      else if (s.grouped) announce(t('srGroups', s.groups.length, s.groups.reduce((a, g) => a + g.moments.length, 0)));
      else announce(t('srResults', s.results.length));
    }
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (snapshot !== s) return;
    s.loadingMore = false;
    const e = err instanceof ApiError ? err : new ApiError('network');
    if (append) {
      renderSearchMore();
      toast(t('errorTitle'));
    } else {
      s.phase = 'error';
      s.error = e;
      renderSearch();
      announce(e.kind === 'rate_limited' ? t('rateTitle') : t('errorTitle'));
    }
  } finally {
    controllers.delete(ctrl);
  }
}

const MAX_OFFSET = 50; // GET /api/search: offset 0–50
let searchList = null;
let searchMore = null;
function renderSearch() {
  const s = snapshot;
  const wrap = el('section', { class: 'results', 'aria-labelledby': 'results-h', 'aria-busy': s.phase === 'loading' ? 'true' : 'false' });
  const total = s.grouped ? s.groups.length : s.results.length;
  const head = el('header', { class: 'results-head' },
    el('h2', { id: 'results-h', class: 'results-title', text: s.phase === 'loading' ? t('findingSources') : s.grouped ? t('groupsTitle', total) : t('resultsTitle', total) }),
    el('p', { class: 'results-q' }, el('span', { text: `“${s.q}”` }), ...filterChips(s.f).map((c) => [el('span', { class: 'sep', 'aria-hidden': 'true', text: '·' }), c]).flat()),
  );
  wrap.append(head);
  searchList = null;
  searchMore = null;
  if (s.phase === 'loading') {
    wrap.append(el('ol', { class: 'vgroups', 'aria-hidden': 'true' }, ...Array.from({ length: 3 }, () => el('li', { class: 'vg is-ghost' }, el('span', { class: 'vg-thumb' }, el('span', { class: 'thumb' })), el('span', { class: 'vg-head' }, el('span', { class: 'ghost-line' }), el('span', { class: 'ghost-line short' })), el('span', { class: 'vg-body' }, el('span', { class: 'ghost-line' }))))));
  } else if (s.phase === 'error') {
    wrap.append(notice(s.error, { onRetry: () => runSearch(route) }));
  } else if (s.phase === 'empty') {
    wrap.append(notice(null));
  } else {
    searchList = el('ol', { class: s.grouped ? 'vgroups' : 'vgroups is-flat', role: 'list' });
    if (s.grouped) s.groups.forEach((g) => searchList.append(groupItem(g)));
    else s.results.forEach((m) => searchList.append(hitItem(m)));
    searchMore = el('div', { class: 'more-row' });
    wrap.append(searchList, searchMore);
    renderSearchMore();
  }
  content.replaceChildren(wrap);
  defineSearchQueue();
  if (!player.isPlaying()) player.cue('search');
}

function defineSearchQueue() {
  const s = snapshot;
  const items = s.grouped ? s.groups.flatMap((g) => g.moments) : s.results;
  player.defineQueue('search', items);
}

function renderSearchMore() {
  const s = snapshot;
  if (!searchMore) return;
  if (!s.hasMore) { searchMore.replaceChildren(); return; }
  // One button, updated in place, so focus stays on it while the page loads.
  let btn = searchMore.querySelector('button');
  if (!btn) {
    btn = el('button', { type: 'button', class: 'btn btn-line', onclick: () => {
      if (snapshot && snapshot.kind === 'search' && !snapshot.loadingMore) runSearch(route, { append: true });
    } }, el('span'));
    searchMore.append(btn);
  }
  if (s.loadingMore) btn.setAttribute('aria-disabled', 'true');
  else btn.removeAttribute('aria-disabled');
  btn.firstChild.textContent = s.loadingMore ? t('loading') : t('loadMore');
}

function appendSearch(added) {
  const s = snapshot;
  if (!searchList) { renderSearch(); return; }
  const items = s.grouped ? s.groups.slice(-added) : s.results.slice(-added);
  const startIndex = searchList.children.length;
  items.forEach((x) => searchList.append(s.grouped ? groupItem(x) : hitItem(x)));
  const total = s.grouped ? s.groups.length : s.results.length;
  const h = $('#results-h');
  if (h) h.textContent = s.grouped ? t('groupsTitle', total) : t('resultsTitle', total);
  renderSearchMore();
  defineSearchQueue();
  const first = searchList.children[startIndex];
  if (first) {
    const target = first.querySelector('.vg-title a, .mo');
    if (target) target.focus({ preventScroll: false });
  }
}

/** A moment row. Its name starts with what it shows ("Play 03:12 …"); the video title is the description. */
function momentButton(m, queue, titleId = '') {
  return el('button', { type: 'button', class: 'mo', 'data-play-key': momentKey(m), 'data-queue': queue, 'aria-describedby': titleId || null },
    el('span', { class: 'mo-time tnum' }, icon('play'), el('span', { class: 'sr-only', text: `${t('play')} ` }), el('span', { text: clock(m.start) })),
    el('span', { class: 'mo-snippet', lang: m.snippet ? langOf(m.channel) : null, text: m.snippet || range(m) }),
  );
}
let vgSeq = 0;

function groupItem(g) {
  const s = snapshot;
  const v = g.video;
  const first = g.moments[0];
  const li = el('li', { class: `vg line-${chCode(v.channel)}`, 'data-video': v.video_id });
  vgSeq += 1;
  const tid = `vg-t${vgSeq}`;
  const lg = langOf(v.channel);
  const thumbBtn = first
    ? el('button', { type: 'button', class: 'vg-thumb', 'data-play-key': momentKey(first), 'data-queue': 'search' },
      el('span', { class: 'sr-only', text: `${t('play')} ${clock(first.start)}: ` }), el('span', { class: 'sr-only', lang: lg, text: v.title }),
      thumb(v), el('span', { class: 'thumb-play', 'aria-hidden': 'true' }, icon('play')))
    : el('span', { class: 'vg-thumb' }, thumb(v));
  const head = el('div', { class: 'vg-head' },
    el('h3', { class: 'vg-title', id: tid, lang: lg }, F.v2 ? el('a', { href: videoHref(v.video_id, { vq: s.q }), 'data-nav': true, text: v.title }) : el('span', { text: v.title })),
    el('p', { class: 'vg-meta' }, metaLine(lineBadge(v.channel), formatDate(v.upload_date), v.duration ? el('span', { class: 'tnum', text: clock(v.duration) }) : null)),
  );
  const body = el('div', { class: 'vg-body' });
  const tl = timeline(v, g.moments, { queue: 'search' });
  if (tl) body.append(tl);
  body.append(el('ol', { class: 'vg-moments', role: 'list' }, ...g.moments.map((m) => el('li', {}, momentButton(m, 'search', tid)))));
  const extra = s.extra[v.video_id] || {};
  const actions = el('div', { class: 'vg-actions' });
  if (F.moments) {
    const busy = extra.phase === 'loading' || extra.phase === 'none';
    actions.append(el('button', { type: 'button', class: 'btn btn-quiet btn-more-in', 'aria-disabled': busy ? 'true' : null, onclick: () => { if (!busy) moreInVideo(g, li); } },
      icon('search'), el('span', { text: extra.phase === 'loading' ? t('moreInVideoLoading') : t('moreInVideo') })));
  }
  if (YT_ID.test(v.video_id) && !MOCK) actions.append(el('a', { class: 'text-link', href: watchUrl(v.video_id, first ? first.start : 0), target: '_blank', rel: 'noopener noreferrer', 'aria-label': t('openYTAria', v.title) }, el('span', { text: t('openYT') }), icon('out')));
  if (extra.phase === 'none') actions.append(el('p', { class: 'vg-note', role: 'status', text: t('moreInVideoNone') }));
  if (actions.childNodes.length) body.append(actions);
  li.append(thumbBtn, head, body);
  return li;
}

async function moreInVideo(g, li) {
  const s = snapshot;
  const id = g.video.video_id;
  s.extra[id] = { phase: 'loading' };
  let node = li;
  const swap = () => {
    const hadFocus = node.contains(document.activeElement);
    const fresh = groupItem(g);
    node.replaceWith(fresh);
    node = fresh;
    if (hadFocus) { const b = fresh.querySelector('.btn-more-in'); if (b) b.focus(); }
    return fresh;
  };
  swap();
  const ctrl = newController();
  try {
    const body = await backend.moments(id, { q: s.q, k: 5 }, ctrl.signal);
    if (snapshot !== s) return;
    const known = new Set(g.moments.map(momentKey));
    const fresh = sanitizeSources(body && body.results).map((m) => ({ ...m, duration: m.duration || g.video.duration })).filter((m) => !known.has(momentKey(m)));
    g.moments = g.moments.concat(fresh).sort((a, b) => a.start - b.start);
    s.extra[id] = { phase: fresh.length ? 'done' : 'none' };
    node = swap();
    defineSearchQueue();
    player.refresh();
    if (fresh.length) {
      announce(t('srMoreLoaded', fresh.length));
      const b = node.querySelector(`[data-play-key="${CSS.escape(momentKey(fresh[0]))}"].mo`);
      if (b) b.focus();
    } else {
      const note = node.querySelector('.vg-note');
      if (note) announce(note.textContent);
    }
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    s.extra[id] = { phase: 'idle' };
    swap();
    toast(t('errorTitle'));
  } finally {
    controllers.delete(ctrl);
  }
}

function hitItem(m) {
  const out = YT_ID.test(m.video_id) && !MOCK;
  vgSeq += 1;
  const tid = `vg-t${vgSeq}`;
  const lg = langOf(m.channel);
  return el('li', { class: `vg hit line-${chCode(m.channel)}` },
    el('button', { type: 'button', class: 'vg-thumb', 'data-play-key': momentKey(m), 'data-queue': 'search' },
      el('span', { class: 'sr-only', text: `${t('play')} ${clock(m.start)}: ` }), el('span', { class: 'sr-only', lang: lg, text: m.title }),
      thumb(m, { duration: false }), el('span', { class: 'thumb-play', 'aria-hidden': 'true' }, icon('play'))),
    el('div', { class: 'vg-head' },
      el('h3', { class: 'vg-title', id: tid, lang: lg }, el('span', { class: 'hit-title', text: m.title })),
      el('p', { class: 'vg-meta' }, metaLine(lineBadge(m.channel), formatDate(m.upload_date))),
    ),
    el('div', { class: 'vg-body' },
      el('ol', { class: 'vg-moments', role: 'list' }, el('li', {}, momentButton(m, 'search', tid))),
      out ? el('div', { class: 'vg-actions' }, el('a', { class: 'text-link', href: watchUrl(m.video_id, m.start), target: '_blank', rel: 'noopener noreferrer', 'aria-label': t('openYTAria', m.title) }, el('span', { text: t('openYT') }), icon('out'))) : null,
    ),
  );
}

// ---------------------------------------------------------------------------
// VIDEO: one interview, the player on top, and "search inside this video".
// ---------------------------------------------------------------------------
let videoFocusPending = false; // SPA navigation: focus the title once it is real
async function viewVideo(r, cached) {
  if (player.playingVideo() && player.playingVideo() !== r.v) player.stop();
  const s = cached || { kind: 'video', id: r.v, video: null, chunks: 0, moments: [], q: r.vq, phase: 'idle', error: null, loaded: false, loadError: null };
  snapshot = s;
  paintVideo();
  if (!s.loaded) {
    s.loaded = true;
    await loadVideoInfo(s);
    if (snapshot !== s) return;
    if (s.q && F.moments && !s.missing && !s.loadError) findInVideo(s.q, { push: false });
  }
  focusVideoTitle(s);
}

async function loadVideoInfo(s) {
  if (!F.v2) return;
  const ctrl = newController();
  s.loadError = null;
  try {
    const body = await backend.video(s.id, ctrl.signal);
    if (snapshot !== s) return;
    s.video = sanitizeVideo(body && body.video);
    s.chunks = Number(body && body.chunks) || 0;
    if (!s.video) s.missing = true;
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (err && err.kind === 'not_found') s.missing = true;
    else s.loadError = err instanceof ApiError ? err : new ApiError('network');
  } finally {
    controllers.delete(ctrl);
  }
  if (snapshot !== s) return;
  paintVideo();
}

function focusVideoTitle(s) {
  if (!videoFocusPending || snapshot !== s) return;
  videoFocusPending = false;
  const h = $('#video-h');
  if (h) { h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); }
}

function videoBase(s) {
  return s.video || { video_id: s.id, title: 'YouTube', channel: 'EO Korea', upload_date: '', duration: null };
}

/**
 * The video page is a shell (title, facts, the in-video search form) that is
 * built once per view and patched afterwards, so focus in the form survives
 * a search; only the results region is replaced.
 */
let vref = null;
function paintVideo() {
  const s = snapshot;
  const v = videoBase(s);
  document.title = `${s.video ? s.video.title : v.title} · eo-search`;
  const startAt = { ...v, video_id: s.id, start: route.t || 0, end: route.t || 0, n: 0, chunk_id: `${s.id}@start` };
  player.defineQueue('video', s.moments.length ? s.moments : [startAt]);
  if (!player.isPlaying()) player.cue('video');

  const fresh = !vref || vref.s !== s || vref.lang !== lang() || !content.contains(vref.wrap);
  if (fresh) {
    const wrap = el('section', { class: 'video-view', 'aria-labelledby': 'video-h' });
    vref = {
      s, lang: lang(), wrap,
      h: el('h2', { id: 'video-h', class: 'video-title' }),
      meta: el('p', { class: 'video-meta' }),
      actions: el('p', { class: 'video-actions' }),
      status: el('div', { class: 'video-status' }),
      find: null,
      found: el('div', { class: 'video-found' }),
    };
    if (F.moments) {
      const field = el('input', { id: 'vq', type: 'search', maxlength: '500', autocomplete: 'off', class: 'composer-input', placeholder: t('videoFindPlaceholder') });
      field.value = s.q || '';
      const f = el('form', { class: 'composer in-video', role: 'search', novalidate: true, 'aria-labelledby': 'vfind-h' },
        el('label', { class: 'sr-only', for: 'vq', text: t('videoFindLabel') }),
        el('span', { class: 'composer-mark', 'aria-hidden': 'true' }, icon('search')),
        field,
        el('button', { type: 'submit', class: 'btn btn-ink composer-go' }, el('span', { text: t('videoFindSubmit') })),
      );
      f.addEventListener('submit', (e) => {
        e.preventDefault();
        const q = field.value.trim();
        if (!q) { field.focus(); return; }
        findInVideo(q, { push: true });
      });
      vref.find = el('div', { class: 'video-find' }, el('h3', { class: 'route-title', id: 'vfind-h', text: t('videoFindLabel') }), f);
    }
    wrap.append(...[vref.h, vref.meta, vref.actions, vref.status, vref.find, vref.found].filter(Boolean));
    content.replaceChildren(wrap);
  }

  // Title and facts.
  vref.h.textContent = s.missing ? t('videoMissing') : s.video ? s.video.title : '…';
  if (s.video) vref.h.setAttribute('lang', langOf(v.channel));
  else vref.h.removeAttribute('lang');
  const facts = s.video ? [
    lineBadge(v.channel), formatDate(v.upload_date),
    v.duration ? el('span', { class: 'tnum', text: `${t('durationLabel')} ${clock(v.duration)}` }) : null,
    s.chunks ? el('span', { class: 'tnum', text: t('videoChunks', formatNumber(s.chunks)) }) : null,
  ].filter(Boolean) : [];
  vref.meta.replaceChildren(...(facts.length ? [metaLine(...facts)] : []));
  vref.meta.hidden = !facts.length;
  const out = YT_ID.test(s.id) && !MOCK && !s.missing;
  if (out && !vref.actions.firstChild) vref.actions.append(el('a', { class: 'text-link', target: '_blank', rel: 'noopener noreferrer' }, el('span', { text: t('openYT') }), icon('out')));
  const link = vref.actions.querySelector('a');
  if (link) {
    link.href = watchUrl(s.id, route.t || 0);
    link.setAttribute('aria-label', t('openYTAria', v.title));
  }
  vref.actions.hidden = !out;

  // Could not load the video facts (not a 404): say so, offer a retry.
  vref.status.replaceChildren(...(s.loadError ? [notice(s.loadError, { compact: true, onRetry: () => loadVideoInfo(s) })] : []));
  vref.status.hidden = !s.loadError;
  if (vref.find) vref.find.hidden = !!s.missing;

  // Results region: the only part that is replaced.
  const found = [];
  if (s.missing) { /* nothing to search */ }
  else if (s.phase === 'loading') found.push(el('p', { class: 'turn-status', text: t('moreInVideoLoading') }));
  else if (s.phase === 'error') found.push(notice(s.error, { onRetry: () => findInVideo(s.q, { push: false }), compact: true }));
  else if (s.phase === 'empty') found.push(notice(null, { compact: true }));
  else if (s.moments.length) {
    found.push(el('h3', { class: 'route-title', id: 'vfound-h', text: t('videoMomentsTitle', s.moments.length) }));
    const tl = timeline(v, s.moments, { queue: 'video' });
    if (tl) found.push(tl);
    found.push(el('ol', { class: 'vg-moments is-wide', role: 'list' }, ...s.moments.map((m) => el('li', {}, momentButton(m, 'video', 'video-h')))));
  }
  const mark = focusMark(vref.found);
  vref.found.replaceChildren(...found);
  focusRestore(vref.found, mark);
  player.refresh();
}

async function findInVideo(q, { push }) {
  const s = snapshot;
  if (!s || s.kind !== 'video') return;
  s.q = q;
  s.phase = 'loading';
  paintVideo();
  if (push) retitleUrl({ view: 'video', v: s.id, t: route.t, vq: q });
  const ctrl = newController();
  try {
    const body = await backend.moments(s.id, { q, k: 8 }, ctrl.signal);
    if (snapshot !== s) return;
    const v = videoBase(s);
    s.moments = sanitizeSources(body && body.results).map((m) => ({ ...m, duration: m.duration || v.duration })).sort((a, b) => a.start - b.start);
    if (!s.video && body && body.video) s.video = sanitizeVideo(body.video);
    s.phase = s.moments.length ? 'done' : 'empty';
    paintVideo();
    announce(s.moments.length ? t('videoMomentsTitle', s.moments.length) : t('emptyTitle'));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    s.phase = 'error';
    s.error = err instanceof ApiError ? err : new ApiError('network');
    paintVideo();
  } finally {
    controllers.delete(ctrl);
  }
}

// ---------------------------------------------------------------------------
// Citation preview (hover / focus). Dismissible with Esc, hoverable, persistent.
// ---------------------------------------------------------------------------
let peekTimer = 0;
let peekFor = null;
function showPeek(cite) {
  const turn = snapshot && snapshot.kind === 'thread' ? snapshot.turns.find((x) => x.id === cite.dataset.turn) : null;
  const s = turn && turn.sources.find((x) => x.n === Number(cite.dataset.n));
  if (!s) return;
  const same = !peek.hidden && peekFor && peekFor.dataset.turn === cite.dataset.turn && peekFor.dataset.n === cite.dataset.n;
  peekFor = cite;
  if (same) { placePeek(cite); return; } // a streaming repaint: keep the open preview
  const lg = langOf(s.channel);
  peek.replaceChildren(
    thumb(s, { duration: false }),
    el('span', { class: 'peek-body' },
      el('span', { class: 'peek-title' }, disc(s.n, s.channel), el('span', { lang: lg, text: s.title })),
      el('span', { class: 'peek-meta' }, metaLine(lineBadge(s.channel), formatDate(s.upload_date), el('span', { class: 'tnum', text: range(s) }))),
      s.snippet ? el('span', { class: 'peek-snippet', lang: lg, text: s.snippet }) : null,
    ),
  );
  peek.hidden = false;
  placePeek(cite);
}
function placePeek(cite) {
  const r = cite.getBoundingClientRect();
  if (r.bottom < 0 || r.top > window.innerHeight) { hidePeek(); return; }
  const w = peek.offsetWidth;
  const h = peek.offsetHeight;
  let x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
  let y = r.bottom + 8;
  if (y + h > window.innerHeight - 8) y = Math.max(8, r.top - h - 8);
  peek.style.left = `${Math.round(x)}px`; // CSSOM
  peek.style.top = `${Math.round(y)}px`;
}
function hidePeek() {
  clearTimeout(peekTimer);
  peek.hidden = true;
  peekFor = null;
}
content.addEventListener('pointerover', (e) => {
  const c = e.target.closest('.cite');
  if (!c || c === peekFor) return;
  clearTimeout(peekTimer);
  peekTimer = setTimeout(() => showPeek(c), 140);
});
content.addEventListener('pointerout', (e) => {
  const c = e.target.closest('.cite');
  if (!c || (e.relatedTarget && (c.contains(e.relatedTarget) || peek.contains(e.relatedTarget)))) return;
  clearTimeout(peekTimer);
  peekTimer = setTimeout(hidePeek, 180);
});
peek.addEventListener('pointerenter', () => clearTimeout(peekTimer));
peek.addEventListener('pointerleave', () => { peekTimer = setTimeout(hidePeek, 160); });
content.addEventListener('focusin', (e) => {
  const c = e.target.closest('.cite');
  if (c) showPeek(c);
  else hidePeek();
});
content.addEventListener('focusout', (e) => {
  // A repaint during streaming can briefly move focus; only hide when it really left.
  const to = e.relatedTarget;
  if (!e.target.closest('.cite')) return;
  if (to && to.closest && to.closest('.cite')) return;
  setTimeout(() => {
    const a = document.activeElement;
    if (!(a && a.closest && a.closest('.cite')) && !(peek.matches(':hover'))) hidePeek();
  }, 0);
});
// Keep the preview attached to its citation while the page scrolls.
let peekFrame = 0;
window.addEventListener('scroll', () => {
  if (peek.hidden || peekFrame) return;
  peekFrame = requestAnimationFrame(() => {
    peekFrame = 0;
    if (peek.hidden) return;
    if (!peekFor || !document.contains(peekFor)) { hidePeek(); return; }
    placePeek(peekFor);
  });
}, { passive: true });

// ---------------------------------------------------------------------------
// Header form + filters
// ---------------------------------------------------------------------------
/**
 * While an answer streams, the header button means "stop" — but only as long
 * as the search box still holds that question. Typing a new one turns it back
 * into "ask", and Enter then starts the new question.
 */
function stopMode() {
  if (!isAsking() || !(route.view === 'ask' || route.view === 'answer')) return false;
  const v = input.value.trim();
  return !v || v === route.q || (askRef && v === askRef.q);
}

function setBusyUi() {
  const busy = isAsking() && (route.view === 'ask' || route.view === 'answer');
  const stopping = stopMode();
  goBtn.classList.toggle('is-stop', stopping);
  goLabel.textContent = stopping ? t('stop') : currentMode() === 'search' ? t('submit') : t('submitAsk');
  form.setAttribute('aria-busy', busy ? 'true' : 'false');
  const cg = $('.thread .composer-go');
  if (cg) {
    if (busy) cg.setAttribute('aria-disabled', 'true');
    else cg.removeAttribute('aria-disabled');
  }
}
input.addEventListener('input', () => { if (isAsking()) setBusyUi(); });

form.addEventListener('submit', (e) => {
  e.preventDefault();
  if (stopMode()) {
    stopAsk();
    return;
  }
  const q = input.value.trim().slice(0, 500);
  if (!q) { input.focus(); return; }
  sg.close();
  const f = currentFilters();
  go({ view: currentMode() === 'search' ? 'search' : 'ask', q, ...f }, { focus: 'none' });
});

form.addEventListener('change', (e) => {
  const tgt = e.target;
  if (tgt === input) return;
  if (tgt.name === 'mode') {
    reflectMode();
    if ((route.view === 'ask' || route.view === 'answer' || route.view === 'search') && input.value.trim()) {
      go({ view: currentMode(), q: input.value.trim().slice(0, 500), ...currentFilters() });
    }
    return;
  }
  if (tgt === selFrom && selTo.value && selFrom.value > selTo.value) selTo.value = selFrom.value;
  if (tgt === selTo && selFrom.value && selTo.value && selTo.value < selFrom.value) selFrom.value = selTo.value;
  const f = currentFilters();
  if (route.view === 'search') go({ view: 'search', q: route.q, ...f });
  else if (route.view === 'ask' || route.view === 'answer') toast(t('filtersNextTurn'));
  else if (route.view === 'home') { route = { ...route, ...f }; history.replaceState(null, '', buildUrl({ view: 'home' })); currentKey = location.search; viewHome(); }
});

function renderExamples() {
  const list = $('#examples-list');
  list.replaceChildren(...t('examples').map((q) => el('li', {},
    el('button', { type: 'button', class: 'example', onclick: () => {
      input.value = q;
      const mode = form.querySelector('input[name="mode"][value="ask"]');
      mode.checked = true;
      reflectMode();
      go({ view: 'ask', q, ...currentFilters() });
    } }, el('span', { text: q }), icon('arrow')),
  )));
}

function populateYears() {
  let first = 2017;
  let last = new Date().getFullYear();
  if (META && Array.isArray(META.channels) && META.channels.length) {
    const firsts = META.channels.map((c) => Number(String(c.first || '').slice(0, 4))).filter(Boolean);
    const lasts = META.channels.map((c) => Number(String(c.last || '').slice(0, 4))).filter(Boolean);
    if (firsts.length) first = Math.min(...firsts);
    if (lasts.length) last = Math.max(...lasts);
  }
  const years = [];
  for (let y = last; y >= first; y -= 1) years.push(String(y));
  const fill = (sel, anyKey) => {
    const keep = sel.value;
    sel.replaceChildren(el('option', { value: '', text: t(anyKey) }), ...years.map((y) => el('option', { value: y, text: y })));
    sel.value = years.includes(keep) ? keep : '';
  };
  fill(selFrom, 'periodAnyFrom');
  fill(selTo, 'periodAnyTo');
  const sorts = [['relevance', 'sortRelevance'], ['newest', 'sortNewest'], ['oldest', 'sortOldest']];
  const keep = selSort.value || 'relevance';
  selSort.replaceChildren(...sorts.map(([v, k]) => el('option', { value: v, text: t(k) })));
  selSort.value = keep;
}

// ---------------------------------------------------------------------------
// Keyboard shortcuts
// ---------------------------------------------------------------------------
document.addEventListener('keydown', (e) => {
  if (e.metaKey || e.ctrlKey || e.altKey || e.isComposing) return;
  const a = document.activeElement;
  const typing = a && (a.tagName === 'INPUT' || a.tagName === 'TEXTAREA' || a.tagName === 'SELECT' || a.isContentEditable);
  if (e.key === 'Escape') {
    if (!peek.hidden) { hidePeek(); return; }
    if (!typing && player.isPlaying()) { player.closePlayer(); return; }
    return;
  }
  if (typing || keysDialog.open || !singleKeys) return;
  if (e.key === '/') { e.preventDefault(); input.focus(); input.select(); }
  else if (e.key === '?') { e.preventDefault(); openKeys(); }
  else if (e.key === 'j' || e.key === 'J') { if (player.step(1)) e.preventDefault(); }
  else if (e.key === 'k' || e.key === 'K') { if (player.step(-1)) e.preventDefault(); }
});

// WCAG 2.1.4: single-character shortcuts can be turned off (remembered).
const KEYS_STORE = 'eo-search.single-keys';
let singleKeys = true;
try { singleKeys = localStorage.getItem(KEYS_STORE) !== 'off'; } catch { /* storage blocked */ }
const keysSingle = $('#keys-single');
keysSingle.checked = singleKeys;
keysSingle.addEventListener('change', () => {
  singleKeys = keysSingle.checked;
  try { localStorage.setItem(KEYS_STORE, singleKeys ? 'on' : 'off'); } catch { /* ignore */ }
  toast(singleKeys ? t('keysOn') : t('keysOff'));
});

function openKeys() {
  if (typeof keysDialog.showModal === 'function') keysDialog.showModal();
}
$('#keys-open').addEventListener('click', openKeys);
$('#keys-close').addEventListener('click', () => keysDialog.close());
keysDialog.addEventListener('click', (e) => { if (e.target === keysDialog) keysDialog.close(); });

// ---------------------------------------------------------------------------
// Language
// ---------------------------------------------------------------------------
for (const btn of $$('.lang-btn')) {
  btn.addEventListener('click', () => {
    if (btn.dataset.lang === lang()) return;
    const title = document.title;
    setLang(btn.dataset.lang, true);
    applyLanguage();
    if (route.view !== 'home') document.title = title; // a view title is the user's query, not UI text
    if (KEEP_LANG) { history.replaceState(null, '', buildUrl(route)); currentKey = location.search; }
    rerender();
  });
}

function rerender() {
  if (route.view === 'home') viewHome();
  else if (snapshot && snapshot.kind === 'thread') renderThread();
  else if (snapshot && snapshot.kind === 'search') renderSearch();
  else if (snapshot && snapshot.kind === 'video') paintVideo();
  player.relabel();
}

function applyLanguage() {
  applyStatic();
  for (const b of $$('.lang-btn')) b.setAttribute('aria-pressed', String(b.dataset.lang === lang()));
  renderExamples();
  populateYears();
  reflectMode();
  renderFooterStats();
}

function renderFooterStats() {
  const node = $('#stats');
  const v = META ? META.videos : HEALTH && HEALTH.ok ? HEALTH.videos : 0;
  const c = META ? META.chunks : HEALTH && HEALTH.ok ? HEALTH.chunks : 0;
  if (!v) { node.hidden = true; return; }
  node.textContent = t('stats', formatNumber(v || 0), formatNumber(c || 0));
  node.hidden = false;
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------
const sg = initSuggest({
  input,
  list: $('#suggest'),
  enabled: () => F.suggest,
  fetcher: (q, signal) => backend.suggest(q, signal),
  onPickVideo: (s) => go({ view: 'video', v: s.video_id, t: 0, vq: '' }, { focus: 'content' }),
  onPickText: (text) => { input.value = text; form.requestSubmit(); },
});

/** Returns 'v2', 'v1' (meta is 404: a v1 server) or 'unknown' (slow / unreachable). */
async function detectFeatures(wait = 3000) {
  let timer = 0;
  const timeout = new Promise((_, rej) => { timer = setTimeout(() => rej(new Error('timeout')), wait); });
  let result = 'unknown';
  try {
    const meta = await Promise.race([backend.meta(), timeout]);
    if (!meta || typeof meta !== 'object' || Array.isArray(meta)) throw new Error('bad meta');
    META = meta;
    const f = meta.features && typeof meta.features === 'object' ? meta.features : {};
    Object.assign(F, {
      v2: true, filters: true, browse: true, suggest: true, moments: true, group: true,
      share: f.share !== false, history: f.history !== false,
    });
    result = 'v2';
  } catch (err) {
    // v1 server (or meta unavailable): keep every v2 feature off for now.
    if (err instanceof ApiError && err.kind === 'not_found') result = 'v1';
  } finally {
    clearTimeout(timer);
  }
  document.body.classList.toggle('has-v2', F.v2);
  return result;
}

/** /api/meta was slow or unreachable at boot: keep trying quietly, then switch v2 on. */
function retryFeatures(attempt = 0) {
  if (attempt >= 4) return;
  setTimeout(async () => {
    const res = await detectFeatures(8000);
    if (res === 'v2') {
      populateYears();
      renderFooterStats();
      if (route.view === 'home') viewHome();
    } else if (res === 'unknown') {
      retryFeatures(attempt + 1);
    }
  }, [4000, 10000, 30000, 60000][attempt]);
}

async function boot() {
  initLive();
  setLang(detectLang());
  setMockThumbs(MOCK);
  const banner = $('#mock-banner');
  banner.hidden = !MOCK;
  if (MOCK) banner.querySelector('p').dataset.i18n = MOCK_V1 ? 'mockBannerV1' : 'mockBanner';
  document.body.classList.toggle('is-mock', MOCK);
  player.initPlayer($('#rail'), { mock: MOCK });
  applyLanguage();
  document.body.dataset.view = route.view;
  const features = await detectFeatures();
  if (features === 'unknown') retryFeatures();
  populateYears();
  history.replaceState(null, '', location.search ? location.search : location.pathname);
  currentKey = location.search;
  show(readRoute());
  renderFooterStats();
  if (!META) {
    backend.health().then((h) => { HEALTH = h; renderFooterStats(); if (route.view === 'home') viewHome(); }).catch(() => {});
  }
}

reducedMotion.addEventListener('change', () => document.body.classList.toggle('reduce-motion', reducedMotion.matches));
boot();
