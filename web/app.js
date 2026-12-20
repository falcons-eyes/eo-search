import { create as createApi, ApiError } from './api.js';
import { renderMarkdown } from './markdown.js';
import { t, detectLang, setLang, lang, applyStatic, formatNumber, formatDate, formatMonth } from './i18n.js';
import {
  $, $$, el, icon, clock, range, chCode, YT_ID, watchUrl, momentKey, sanitizeSources, sanitizeSource, sanitizeVideo,
  lineBadge, disc, metaLine, thumb, timeline, setMockThumbs, initLive, announce, toast, copyText, scrollBehavior, langOf,
} from './dom.js';
import * as player from './player.js';
import { initSuggest } from './suggest.js';
import { createComposer } from './composer.js';
import { pager } from './pager.js';
import * as convos from './convos.js';
import { createInsights, parseTerms, setVizViews } from './insights.js';
import { sanitizeHeat, paintHeat, heatLegend } from './heat.js';
import { createCompare, parseIds } from './compare.js';
import { createPeopleViz } from './people-viz.js';
import { loadCatalog, exploreSection, pick, promptOf } from './explore.js';
import {
  PID_RE, KINDS, sanitizeCard, sanitizeDetail, nameOf, companyRole, eraText, avatar, aiTag, disclaimerLine,
  disclaimerText, personaCard, ghostPersonaCards, profileContent, profileQueue, pk, initials, channelBadges,
} from './personas.js';

// ---------------------------------------------------------------------------
// Config: web/config.js (generated at deploy) sets window.EO_CONFIG.apiBase.
// Empty apiBase, ?mock=1 (v3), ?mock=v2 or ?mock=v1 → local fixtures (mock.js).
// ---------------------------------------------------------------------------
const bootParams = new URLSearchParams(location.search);
const API_BASE = normalizeBase((window.EO_CONFIG && window.EO_CONFIG.apiBase) || '');
const MOCK_PARAM = ['1', 'v1', 'v2'].includes(bootParams.get('mock')) ? bootParams.get('mock') : '';
const MOCK = !!MOCK_PARAM || !API_BASE;
const MOCK_VERSION = MOCK_PARAM === 'v1' ? 1 : MOCK_PARAM === 'v2' ? 2 : 3;
const KEEP_LANG = bootParams.has('lang');
// The use-case catalog: curated file in production, the invented stub in sample mode.
const UC_PARAM = bootParams.get('uc') === 'real' ? 'real' : '';
const CATALOG_PATH = MOCK && !UC_PARAM ? './mock-usecases.data.js' : './usecases.data.js';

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
const backend = MOCK ? (await import('./mock.js')).createMock({ version: MOCK_VERSION }) : createApi(API_BASE);

/** What the server can do. Everything v2 starts off and is switched on by /api/meta. */
const F = { v2: false, filters: false, browse: false, suggest: false, moments: false, group: false, share: false, history: false, personas: false, viz: false, heat: false };
let META = null;
let HEALTH = null;
let CATALOG = null;
/** Learned from the first /api/search answer: true = v3 page fields, false = v2 (offset ≤ 50). */
let SEARCH_V3 = null;
let THREADS = null; // v3 threads: true once `done` carries parent_id or /api/threads answers

// ---------------------------------------------------------------------------
// DOM
// ---------------------------------------------------------------------------
const form = $('#search-form');
const input = $('#q');
const content = $('#content');
const selFrom = $('#from');
const selTo = $('#to');
const selSort = $('#sort');
const peek = $('#peek');
const keysDialog = $('#keys');
const navCeo = $('#nav-ceo');
const navViz = $('#nav-viz');
const finePointer = window.matchMedia('(pointer: fine)');

// ---------------------------------------------------------------------------
// Routing. Every view lives in the URL; back/forward restore from a cache so
// they never re-spend an LLM call.
// ---------------------------------------------------------------------------
const ID_RE = /^[A-Za-z0-9_-]{10,16}$/;
const THREAD_RE = /^[A-Za-z0-9_-]{8,64}$/; // minted share ids (POST /api/threads)
const VID_RE = /^[A-Za-z0-9_-]{6,32}$/;
const YEAR_RE = /^\d{4}$/;
const MAX_PAGE = 20; // search: the server caps offsets
const CEO_MAX_PAGE = 100; // people: checked against `total` after load
const CSORTS = ['featured', 'videos', 'name', 'recent'];
const LIB_MAX_PAGE = 1000; // library: no offset cap; checked against `total` after load

function readRoute(search = location.search) {
  const p = new URLSearchParams(search);
  const r = {
    view: 'home', q: (p.get('q') || '').trim().slice(0, 500), a: '', th: '', v: '', t: 0, vq: '', lq: '',
    ceo: '', cq: '', kind: 'all', cch: 'all', csort: 'featured', viz: '', kw: '', vch: 'all', mkind: 'all', ids: '',
    mode: p.get('mode') === 'search' ? 'search' : 'ask',
    ch: ['ko', 'en'].includes(p.get('ch')) ? p.get('ch') : 'all',
    from: YEAR_RE.test(p.get('from') || '') ? p.get('from') : '',
    to: YEAR_RE.test(p.get('to') || '') ? p.get('to') : '',
    sort: ['newest', 'oldest'].includes(p.get('sort')) ? p.get('sort') : 'relevance',
    p: Math.max(1, Number.parseInt(p.get('p') || '1', 10) || 1),
  };
  const v = p.get('v') || '';
  const a = p.get('a') || '';
  const th = p.get('t') || '';
  if (VID_RE.test(v)) {
    r.view = 'video';
    r.v = v;
    r.t = Math.max(0, Number.parseInt(th || '0', 10) || 0);
    r.vq = (p.get('vq') || '').trim().slice(0, 500);
  } else if (p.has('ceo')) {
    // "CEO와 대화": ?ceo= is the gallery, ?ceo=<id> one person's chat (&a= a saved answer, &q= ask now).
    const id = (p.get('ceo') || '').trim();
    if (PID_RE.test(id)) {
      r.view = 'persona';
      r.ceo = id;
      if (ID_RE.test(a)) r.a = a;
    } else {
      r.view = 'ceos';
      r.q = '';
      r.cq = (p.get('cq') || '').trim().slice(0, 100);
      r.kind = KINDS.includes(p.get('kind')) ? p.get('kind') : 'all';
      r.cch = ['ko', 'en'].includes(p.get('cch')) ? p.get('cch') : 'all';
      r.csort = CSORTS.includes(p.get('csort')) ? p.get('csort') : 'featured';
      r.p = Math.min(CEO_MAX_PAGE, r.p);
    }
  } else if (['trends', 'map', 'compare', 'debates', 'journeys', 'network'].includes(p.get('viz'))) {
    // v5 visual views: ?viz=trends (&kw=ai,covid &vch=ko), ?viz=map (&mkind=investor),
    // ?viz=compare (&ids=a,b,c).
    r.view = 'viz';
    r.viz = p.get('viz');
    r.q = '';
    r.kw = parseTerms(p.get('kw')).join(',');
    r.vch = ['ko', 'en'].includes(p.get('vch')) ? p.get('vch') : 'all';
    r.mkind = KINDS.includes(p.get('mkind')) ? p.get('mkind') : 'all';
    r.ids = parseIds(p.get('ids')).join(',');
  } else if (p.get('lib') === '1') {
    r.view = 'library';
    r.p = Math.min(LIB_MAX_PAGE, r.p);
    r.lq = (p.get('lq') || '').trim().slice(0, 100);
    if (r.sort === 'relevance') r.sort = 'newest';
  } else if (THREAD_RE.test(th)) {
    r.view = 'answer';
    r.th = th;
  } else if (ID_RE.test(a)) {
    r.view = 'answer';
    r.a = a;
  } else if (r.q) {
    r.view = r.mode === 'search' ? 'search' : 'ask';
  }
  if (r.view !== 'library' && r.view !== 'ceos') r.p = Math.min(MAX_PAGE, r.p);
  return r;
}

function buildUrl(r) {
  const p = new URLSearchParams();
  if (MOCK_PARAM) p.set('mock', MOCK_PARAM);
  if (UC_PARAM) p.set('uc', UC_PARAM);
  if (KEEP_LANG) p.set('lang', lang());
  if (r.view === 'video') {
    p.set('v', r.v);
    if (r.t) p.set('t', String(Math.floor(r.t)));
    if (r.vq) p.set('vq', r.vq);
  } else if (r.view === 'library') {
    p.set('lib', '1');
    if (r.ch && r.ch !== 'all') p.set('ch', r.ch);
    if (r.from) p.set('from', r.from);
    if (r.to) p.set('to', r.to);
    if (r.sort === 'oldest') p.set('sort', 'oldest');
    if (r.lq) p.set('lq', r.lq);
    if (r.p > 1) p.set('p', String(r.p));
  } else if (r.view === 'viz') {
    p.set('viz', ['map', 'compare', 'debates', 'journeys', 'network'].includes(r.viz) ? r.viz : 'trends');
    if (r.viz === 'compare') {
      if (r.ids) p.set('ids', r.ids);
    } else if (r.viz === 'map') {
      if (r.mkind && r.mkind !== 'all') p.set('mkind', r.mkind);
    } else {
      if (r.kw) p.set('kw', r.kw);
      if (r.vch && r.vch !== 'all') p.set('vch', r.vch);
    }
  } else if (r.view === 'ceos') {
    p.set('ceo', '');
    if (r.cq) p.set('cq', r.cq);
    if (r.kind && r.kind !== 'all') p.set('kind', r.kind);
    if (r.cch && r.cch !== 'all') p.set('cch', r.cch);
    if (r.csort && r.csort !== 'featured') p.set('csort', r.csort);
    if (r.p > 1) p.set('p', String(r.p));
  } else if (r.view === 'persona') {
    p.set('ceo', r.ceo);
    if (r.a) p.set('a', r.a);
    else if (r.q) p.set('q', r.q);
  } else if (r.view === 'answer' && r.th) {
    p.set('t', r.th);
  } else if (r.view !== 'home') {
    if (r.q) p.set('q', r.q);
    if (r.view === 'search') p.set('mode', 'search');
    if (r.ch && r.ch !== 'all') p.set('ch', r.ch);
    if (r.from) p.set('from', r.from);
    if (r.to) p.set('to', r.to);
    if (r.view === 'search' && r.sort && r.sort !== 'relevance') p.set('sort', r.sort);
    if (r.view === 'search' && r.p > 1) p.set('p', String(r.p));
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

let navigatedEarly = false; // the visitor acted before boot() finished its first paint
function go(next, { replace = false, focus = 'none' } = {}) {
  navigatedEarly = true;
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

const insights = createInsights({
  backend,
  content,
  newController: () => newController(),
  releaseController: (c) => controllers.delete(c),
  notice: (err, opts) => notice(err, opts),
  momentButton: (m, queue) => momentButton(m, queue),
  toast: (msg) => toast(msg),
  personaHref: (id) => personaHref(id),
  go: (id) => go({ view: 'persona', ceo: id }, { focus: 'content' }),
  setUrl: (patch) => { if (route.view === 'viz') retitleUrl({ ...route, ...patch }); },
});
const compare = createCompare({
  backend,
  content,
  newController: () => newController(),
  releaseController: (c) => controllers.delete(c),
  notice: (err, opts) => notice(err, opts),
  personaHref: (id) => personaHref(id),
  setUrl: (patch) => { if (route.view === 'viz' && route.viz === 'compare') retitleUrl({ ...route, ...patch }); },
});
const peopleViz = createPeopleViz({
  backend,
  content,
  newController: () => newController(),
  releaseController: (c) => controllers.delete(c),
  notice: (err, opts) => notice(err, opts),
  personaHref: (id) => personaHref(id),
});
const PVIZ = ['debates', 'journeys', 'network'];
function newController() {
  const c = new AbortController();
  controllers.add(c);
  return c;
}

const isChatView = (v = route.view) => v === 'ask' || v === 'answer' || v === 'persona';

function show(r, { focus = 'none' } = {}) {
  // A search page past the cap was clamped: let the URL say the page we show.
  if (r.view === 'search' && new URLSearchParams(location.search).get('p') !== (r.p > 1 ? String(r.p) : null)) {
    history.replaceState(null, '', buildUrl(r));
    currentKey = location.search;
  }
  const prevView = route.view;
  const sameLibrary = prevView === 'library' && r.view === 'library' && lib && content.contains(lib.wrap);
  const sameCeos = prevView === 'ceos' && r.view === 'ceos' && gal && content.contains(gal.wrap);
  if (profileDlg && profileDlg.open) profileDlg.close();
  abortAll();
  // The aborted ask belongs to the view we are leaving: forget it, so it can
  // neither mark a turn of the next view "stopped" nor announce into it.
  askCtrl = null;
  askRef = null;
  recordLoading = null;
  clearWaits();
  hidePeek();
  route = r;
  syncControls(r);
  document.body.dataset.view = r.view;
  document.body.classList.toggle('is-chat', isChatView(r.view));
  paintNav();
  const cached = cache.get(currentKey);
  snapshot = null;
  player.clearQueues();
  videoFocusPending = focus === 'content' && r.view === 'video';

  if (r.view === 'home') {
    player.stop();
    document.title = t('title');
    viewHome();
  } else if (isChatView(r.view)) {
    if (cached && cached.kind === 'thread') {
      snapshot = cached;
      for (const turn of snapshot.turns) {
        if (turn.phase === 'loading' || turn.phase === 'streaming') {
          turn.phase = turn.answer || turn.sources.length ? 'done' : 'error';
          turn.stopped = true;
          if (!turn.error && turn.phase === 'error') turn.error = new ApiError('network');
        }
      }
      renderThread();
    } else if (r.view === 'persona') {
      openPersona(r, { focus });
    } else if (r.view === 'answer') {
      loadRecorded(r);
    } else {
      startThread(r, { focus });
    }
  } else if (r.view === 'search') {
    if (settled(cached, 'search')) {
      snapshot = cached;
      renderSearch();
    } else {
      runSearch(r);
    }
  } else if (r.view === 'library') {
    viewLibrary(r, settled(cached, 'library') ? cached : null, { keepShell: sameLibrary });
  } else if (r.view === 'ceos') {
    viewCeos(r, settled(cached, 'ceos') ? cached : null, { keepShell: sameCeos });
  } else if (r.view === 'video') {
    viewVideo(r, cached && cached.kind === 'video' ? cached : null);
  } else if (r.view === 'viz') {
    snapshot = { kind: 'viz', r };
    if (r.viz !== 'compare') compare.leave();
    if (!PVIZ.includes(r.viz)) peopleViz.leave();
    if (r.viz === 'compare' || PVIZ.includes(r.viz)) insights.leave();
    if (r.viz === 'compare') compare.view(r);
    else if (PVIZ.includes(r.viz)) peopleViz.view(r);
    else if (r.viz === 'map') insights.viewMap(r);
    else insights.viewTrends(r);
  }
  if (r.view !== 'viz') { insights.leave(); compare.leave(); peopleViz.leave(); }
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

/**
 * A list snapshot from the back/forward cache is reused only once its load had
 * finished: one left while loading (its request was aborted) loads again.
 */
function settled(c, kind) {
  return !!(c && c.kind === kind && c.phase !== 'loading' && c.phase !== 'error');
}

function syncControls(r) {
  if (r.view === 'search') input.value = r.q;
  else if (r.view !== 'video') input.value = '';
  const mode = r.view === 'search' ? 'search' : ['home', 'library', 'video', 'ceos', 'viz'].includes(r.view) ? currentMode() : 'ask';
  form.querySelector(`input[name="mode"][value="${mode}"]`).checked = true;
  if (!['library', 'video', 'ceos', 'persona', 'viz'].includes(r.view)) {
    form.querySelector(`input[name="channel"][value="${r.ch}"]`).checked = true;
    selFrom.value = r.from;
    selTo.value = r.to;
    selSort.value = r.view === 'search' ? r.sort : 'relevance';
  }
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
  $('#go .go-label').textContent = mode === 'search' ? t('submit') : t('submitAsk');
}

// ---------------------------------------------------------------------------
// Shared bits
// ---------------------------------------------------------------------------
function noticeText(err) {
  if (!err) return [t('emptyTitle'), t('emptyBody')];
  if (err.kind === 'rate_limited') return [t('rateTitle'), err.retryAfter ? t('rateBodySec', err.retryAfter) : t('rateBody')];
  if (err.kind === 'busy') return [t('busyTitle'), err.retryAfter ? t('busyWait', err.retryAfter) : t('errorBody')];
  if (err.kind === 'unavailable') return [t('unavailableTitle'), t('unavailableBody')];
  if (err.kind === 'bad_request') return [t('errorTitle'), t('badRequest')];
  return [t('errorTitle'), t('errorBody')];
}

function notice(err, { onRetry, compact = false } = {}) {
  const [title, body] = noticeText(err);
  const kind = !err ? 'empty' : err.kind === 'rate_limited' || err.kind === 'busy' ? 'rate' : 'error';
  const box = el('div', { class: `notice notice-${kind}${compact ? ' is-compact' : ''}`, role: err ? 'alert' : null },
    el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: !err ? '0' : err.kind === 'rate_limited' ? '429' : err.kind === 'busy' || err.kind === 'unavailable' ? '503' : '!' }),
    el('div', { class: 'notice-text' },
      el('p', { class: 'notice-title', text: title }),
      el('p', { class: 'notice-body', text: body }),
      err && err.requestId ? el('p', { class: 'notice-id tnum', text: t('requestId', err.requestId) }) : null,
    ),
  );
  if (err && onRetry) box.append(el('button', { type: 'button', class: 'btn btn-line', onclick: onRetry }, icon('retry'), el('span', { text: t('retry') })));
  return box;
}

function filterChips(f) {
  const parts = [];
  if (f.ch && f.ch !== 'all') parts.push(lineBadge(f.ch === 'ko' ? 'EO Korea' : 'EO'));
  if (f.from || f.to) parts.push(el('span', { class: 'chip-range tnum', text: t('filterSummaryRange', f.from, f.to) }));
  return parts;
}
const joinWithDots = (nodes) => nodes.map((m, i) => [i ? el('span', { class: 'sep', 'aria-hidden': 'true', text: '·' }) : null, m]).flat().filter(Boolean);

function videoHref(id, extra = {}) {
  return buildUrl({ view: 'video', v: id, t: extra.t || 0, vq: extra.vq || '' });
}
const libraryHref = (f = {}) => buildUrl({ view: 'library', ch: f.ch || 'all', from: f.from || '', to: f.to || '', sort: f.sort || 'newest', lq: f.lq || '', p: f.p || 1 });

function videoCard(v) {
  return el('li', { class: 'vcard' },
    el('a', { class: 'vcard-hit', href: videoHref(v.video_id), 'data-nav': true },
      thumb(v),
      el('span', { class: 'vcard-title', lang: langOf(v.channel), text: v.title }),
      el('span', { class: 'vcard-meta' }, metaLine(lineBadge(v.channel), formatDate(v.upload_date))),
    ),
  );
}
const ghostCards = (n) => Array.from({ length: n }, () => el('li', { class: 'vcard is-ghost', 'aria-hidden': 'true' }, el('span', { class: 'thumb' }), el('span', { class: 'ghost-line' }), el('span', { class: 'ghost-line short' })));

// ---------------------------------------------------------------------------
// HOME: composer + examples live in the band; content holds 둘러보기,
// recent chats, the channel map and the latest videos.
// ---------------------------------------------------------------------------
let homeCtrl = null; // the latest-videos request of the current home render
const exploreState = { cat: 'pick', open: new Set(), all: false };
let recentOpen = false;

function viewHome() {
  if (homeCtrl) { homeCtrl.abort(); homeCtrl = null; }
  const wrap = el('div', { class: 'home' });
  let ex = null;
  if (CATALOG) {
    if (!CATALOG.categories.some((c) => c.id === exploreState.cat)) exploreState.cat = CATALOG.categories[0] ? CATALOG.categories[0].id : '';
    ex = exploreSection(usableCatalog(), exploreState, startUseCase);
    if (ex) wrap.append(ex);
  }
  // "창업가와 대화해 보기": the first row of 둘러보기 (or a section of its own without the catalog).
  if (F.personas) {
    const row = personaRow(ex ? 'h3' : 'h2');
    if (ex) ex.insertBefore(row, ex.children[1] || null);
    else wrap.prepend(row);
  }
  const rec = recentSection({ where: 'home' });
  if (rec) wrap.append(rec);
  wrap.append(networkStrip());
  if (F.browse) wrap.append(latestSection());
  content.replaceChildren(wrap);
}

/**
 * Only the use cases this server can run as written: a library card needs
 * /api/videos, and a card with a year range needs the v2 filters (a v1 server
 * would silently drop them).
 */
function usableCatalog() {
  const ok = (u) => (u.mode !== 'videos' || F.browse) && (F.filters || (!u.filters.from && !u.filters.to));
  const cases = CATALOG.cases.filter(ok);
  if (cases.length === CATALOG.cases.length) return CATALOG;
  const ids = new Set(cases.map((u) => u.id));
  const used = new Set(cases.flatMap((u) => u.categories));
  return {
    ...CATALOG,
    cases,
    sections: CATALOG.sections.map((x) => ({ ...x, items: x.items.filter((id) => ids.has(id)) })).filter((x) => x.items.length),
    categories: CATALOG.categories.filter((c, i) => i === 0 || used.has(c.id)),
  };
}

function startUseCase(u) {
  if (isBusy()) return;
  const f = u.filters;
  if (u.mode === 'videos') {
    go({ view: 'library', ch: f.ch, from: f.from, to: f.to, sort: 'newest', lq: '', p: 1 }, { focus: 'content' });
    return;
  }
  const q = promptOf(u);
  if (!q) return;
  if (u.mode === 'search') go({ view: 'search', q, ch: f.ch, from: f.from, to: f.to, sort: 'relevance', p: 1 }, { focus: 'content' });
  else go({ view: 'ask', q, ch: f.ch, from: f.from, to: f.to });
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
        const run = el('span', { class: 'line-run' });
        run.style.setProperty('--from', `${from}%`); // CSSOM
        run.style.setProperty('--to', `${to}%`);
        track.append(run);
      }
      list.append(el('li', { class: `line-row line-${chCode(name)}` },
        el('a', { class: 'line-name', href: libraryHref({ ch: chCode(name) }), 'data-nav': true }, el('span', { class: 'line-dot', 'aria-hidden': 'true' }), el('span', { text: name === 'EO Korea' ? t('channelKo') : t('channelEn') })),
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
  const count = el('span', { class: 'section-aside tnum' });
  sec.append(el('div', { class: 'section-head' },
    el('h2', { id: 'latest-h', class: 'section-title', text: t('latestTitle') }),
    el('p', { class: 'section-tools' }, count,
      el('a', { class: 'more-link', href: libraryHref({ ch: f.ch, from: f.from, to: f.to }), 'data-nav': true }, el('span', { text: t('libLink') }), icon('chev'))),
  ));
  const grid = el('ul', { class: 'vgrid', role: 'list' });
  sec.append(grid);
  const paint = () => {
    grid.replaceChildren(...home.items.map(videoCard));
    count.textContent = home.total ? t('videosTotal', formatNumber(home.total)) : '';
  };
  if (home.key === key && home.items.length) { paint(); return sec; }
  if (homeCtrl) homeCtrl.abort();
  const ctrl = newController();
  homeCtrl = ctrl;
  grid.replaceChildren(...ghostCards(8));
  backend.videos({ channel: f.ch, from: f.from, to: f.to, sort: 'newest', limit: 8, offset: 0 }, ctrl.signal).then((body) => {
    if (ctrl.signal.aborted) return;
    home.items = (Array.isArray(body && body.items) ? body.items : []).map(sanitizeVideo).filter(Boolean);
    home.total = Number(body && body.total) || home.items.length;
    home.key = key;
    paint();
  }).catch((err) => {
    if (err && err.name === 'AbortError') return;
    sec.hidden = true; // browse is optional: hide it quietly on failure
  }).finally(() => {
    controllers.delete(ctrl);
    if (homeCtrl === ctrl) homeCtrl = null;
  });
  return sec;
}

// ---------------------------------------------------------------------------
// HOME: "창업가와 대화해 보기" (six featured people)
// ---------------------------------------------------------------------------
const homeP = { items: [], total: 0, loaded: false };
const personaHref = (id) => buildUrl({ view: 'persona', ceo: id });
const ceosHref = (f = {}) => buildUrl({ view: 'ceos', cq: f.cq || '', kind: f.kind || 'all', cch: f.cch || 'all', csort: f.csort || 'featured', p: f.p || 1 });

function personaRow(level) {
  const hid = 'pr-h';
  const row = el(level === 'h2' ? 'section' : 'div', { class: `prow${level === 'h2' ? '' : ' is-in-explore'}`, 'aria-labelledby': hid });
  const more = el('a', { class: 'more-link', href: ceosHref(), 'data-nav': true }, el('span', { text: t('homeCeoAllBare') }), icon('chev'));
  row.append(
    el('div', { class: level === 'h2' ? 'section-head' : 'prow-head' },
      el(level, { id: hid, class: level === 'h2' ? 'section-title' : 'prow-h', text: t('homeCeoTitle') }), more),
    el('p', { class: 'prow-note', text: t('ceoNoteAll') }),
  );
  const grid = el('ul', { class: 'pgrid is-row', role: 'list' });
  row.append(grid);
  const paint = () => {
    grid.replaceChildren(...homeP.items.map((p) => personaCard(p, personaHref(p.id), { headingLevel: level === 'h2' ? 'h3' : 'h4' })));
    more.firstChild.textContent = homeP.total > homeP.items.length ? t('homeCeoAll', formatNumber(homeP.total)) : t('homeCeoAllBare');
    row.hidden = !homeP.items.length;
  };
  if (homeP.loaded) { paint(); return row; }
  grid.replaceChildren(...ghostPersonaCards(6));
  // One request however often home repaints meanwhile; a failure hides the row quietly.
  if (!homeP.req) {
    homeP.req = backend.personas({ sort: 'featured', limit: 6, offset: 0 }).then((body) => {
      homeP.items = (Array.isArray(body && body.personas) ? body.personas : []).map(sanitizeCard).filter(Boolean).slice(0, 6);
      homeP.total = Math.max(homeP.items.length, Math.floor(Number(body && body.total) || 0));
      homeP.loaded = true;
    }).finally(() => { homeP.req = null; });
  }
  homeP.req.then(() => { if (document.contains(row)) paint(); }, () => { row.hidden = true; });
  return row;
}

// ---------------------------------------------------------------------------
// RECENT CHATS (this device only)
// ---------------------------------------------------------------------------
function convoHref(c) {
  const last = convos.lastAnswer(c);
  if (!last) return '';
  if (c.persona) return buildUrl({ view: 'persona', ceo: c.persona.id, a: last });
  const first = c.turns.length === 1;
  return first ? buildUrl({ view: 'ask', q: c.turns[0].q, ch: 'all', a: last }) : buildUrl({ view: 'answer', a: last });
}

/** The recent-chat list, for home (a section) or the chat view (a panel). */
function recentSection({ where }) {
  const all = convos.list();
  if (!all.length) return null;
  const hid = `recent-h-${where}`;
  const limit = where === 'home' && !recentOpen ? 4 : all.length;
  const cur = snapshot && snapshot.kind === 'thread' ? snapshot.convoId : '';
  const sec = el('section', { class: `recent recent-${where}`, 'aria-labelledby': hid });
  const clearRow = el('p', { class: 'recent-clear' });
  const askClear = () => {
    const yes = el('button', { type: 'button', class: 'btn btn-danger', onclick: () => {
      convos.clear();
      toast(t('recentCleared')); // the toast is a live region: no second announce()
      if (where === 'home') { viewHome(); const h = $('#explore-h') || $('#network-h'); if (h) { h.setAttribute('tabindex', '-1'); h.focus(); } } else if (chat) {
        paintChatBar();
        (chat.recentBtn || chat.bar.querySelector('button') || composer.textarea).focus();
      }
    } }, el('span', { text: t('recentClearYes') }));
    clearRow.replaceChildren(
      el('span', { class: 'recent-ask', text: t('recentClearAsk') }), yes,
      el('button', { type: 'button', class: 'btn btn-quiet', onclick: () => { paintClear(); clearRow.querySelector('button').focus(); } }, el('span', { text: t('editCancel') })),
    );
    yes.focus();
  };
  const paintClear = () => clearRow.replaceChildren(el('button', { type: 'button', class: 'btn btn-quiet', onclick: askClear }, el('span', { text: t('recentClear') })));
  paintClear();
  // A chat with a persona shows who it was with (initials, name and the AI tag).
  const list = el('ul', { class: 'recent-list', role: 'list' }, ...all.slice(0, limit).map((c) => el('li', {},
    el('a', { class: `recent-link${c.persona ? ' is-persona' : ''}`, href: convoHref(c), 'data-nav': true, 'aria-current': c.id === cur ? 'page' : null },
      c.persona ? avatar({ name: c.persona.name }, 'xs') : icon('clock'),
      el('span', { class: 'recent-main' },
        c.persona ? el('span', { class: 'recent-who' }, el('span', { class: 'recent-name', text: pk(c.persona.name) || t('personaGoneTitle') }), el('span', { class: 'sr-only', text: ' · ' }), aiTag(), el('span', { class: 'sr-only', text: ': ' })) : null,
        el('span', { class: 'recent-title', text: c.title })),
      el('span', { class: 'sr-only', text: ' · ' }),
      el('span', { class: 'recent-meta tnum', text: [t('recentTurns', c.turns.length), c.at ? formatDate(new Date(c.at).toISOString()) : ''].filter(Boolean).join(' · ') }),
    ),
  )));
  const head = el('div', { class: 'section-head' },
    el(where === 'home' ? 'h2' : 'h2', { id: hid, class: where === 'home' ? 'section-title' : 'panel-title', text: t('recentTitle') }),
  );
  if (where === 'home' && all.length > 4) {
    head.append(el('button', { type: 'button', class: 'more-link', 'aria-expanded': String(recentOpen), onclick: () => {
      recentOpen = !recentOpen;
      viewHome();
      const b = $('.recent-home .more-link');
      if (b) b.focus();
    } }, el('span', { text: recentOpen ? t('recentLess') : t('recentMore', all.length) }), icon('chev', recentOpen ? 'is-open' : '')));
  }
  sec.append(head, list, el('div', { class: 'recent-foot' }, el('p', { class: 'recent-note', text: t('recentNote') }), clearRow));
  return sec;
}

function persistConvo() {
  if (!snapshot || snapshot.kind !== 'thread' || !snapshot.convoId) return;
  const turns = snapshot.turns.filter((x) => x.q).map((x) => ({ q: x.q, a: x.answer_id || null }));
  // The persona comes from the chat itself (route / answers), so a chat saved
  // while the profile is still loading (or failed to load) still belongs to it.
  const card = snapshot.persona || snapshot.turns.map((x) => x.personaCard).find(Boolean) || null;
  const who = snapshot.personaId ? { id: snapshot.personaId, name: card ? card.name : { ko: '', en: '' } } : null;
  convos.save({ id: snapshot.convoId, title: turns[0] ? turns[0].q : '', turns, persona: who });
  // Keep the bar in step (the first saved answer adds the "최근 대화" button),
  // without stealing focus from wherever it is.
  if (chat && !chat.bar.contains(document.activeElement)) paintChatBar();
}

// ---------------------------------------------------------------------------
// CHAT: a conversation log of turns (your question, then the answer with its
// cited moments), a docked composer, and the player rail.
// ---------------------------------------------------------------------------
let turnSeq = 0;
const refs = new Map(); // turn.id -> DOM refs
const STAGES = ['rewriting', 'searching', 'generating'];
// v3 `event: quality`. 'ok' and unknown values show nothing; flags are not shown.
const QUALITIES = new Set(['partial', 'unverified', 'no_evidence']);
// The server's blocking persona flags (persona_prompts.PERSONA_BLOCKING).
const PERSONA_BLOCKING = new Set(['ai_leak', 'no_disclosure', 'persona_promise', 'identity_contradiction']);
const personaBlocked = (turn) => !!(snapshot && snapshot.personaId && Array.isArray(turn.flags) && turn.flags.some((x) => PERSONA_BLOCKING.has(x)));
const stageText = (s) => t(s === 'rewriting' ? 'stageRewriting' : s === 'generating' ? 'stageGenerating' : 'stageSearching');

const composer = createComposer({ id: 'cmp', onSend: (q) => sendFromComposer(q), onStop: () => stopAsk() });
let chat = null; // { wrap, log, bar, recentBtn, panel, jump }
let pinned = true; // follow the newest content while it streams

function newTurn(q, f) {
  turnSeq += 1;
  return {
    id: `t${turnSeq}`, q, f: { ch: f.ch, from: f.from, to: f.to },
    phase: 'loading', sources: [], answer: '', followups: [], answer_id: '', search_q: '', parent_id: '',
    error: null, streamError: '', stopped: false, shared: false, created_at: '', stage: 'searching', stages: ['searching', 'generating'],
    related: null, editing: false, retries: 0, auto: true, waitUntil: 0, quality: '',
  };
}

function startThread(r, { focus } = {}) {
  snapshot = { kind: 'thread', turns: [], convoId: convos.newId(), truncated: false, parentLink: '' };
  if (r.view === 'persona') attachPersona(snapshot, r.ceo);
  const turn = newTurn(r.q, r.view === 'persona' ? NO_FILTERS : r);
  snapshot.turns.push(turn);
  document.title = `${r.q} · ${t('brand')}`;
  renderThread();
  pinned = true;
  askTurn(turn);
  if (focus !== 'content') focusAfterSend(turn);
}

// ---------------------------------------------------------------------------
// CEO와 대화: a thread snapshot with a persona (personaId, persona, personaState).
// The persona's profile loads beside the conversation; questions go to
// POST /api/personas/{id}/ask and need only the id.
// ---------------------------------------------------------------------------
const NO_FILTERS = { ch: 'all', from: '', to: '' };
const personaCache = new Map(); // id -> detail

function openPersona(r) {
  if (r.a) { loadRecorded(r); return; }
  snapshot = { kind: 'thread', turns: [], convoId: convos.newId(), truncated: false, parentLink: '' };
  attachPersona(snapshot, r.ceo);
  document.title = personaTitle(snapshot);
  renderThread();
  // A link's question (?ceo=<id>&q=) only fills the composer: the visitor sends it.
  if (r.q && chat) composer.fill(r.q);
}

const personaTitle = (s) => [s.persona ? nameOf(s.persona) : '', t('ceoTitle'), t('brand')].filter(Boolean).join(' · ');

/**
 * Give a thread its persona: from the cache, else a card we already have
 * (a shared thread's record), then the full profile from the server.
 */
function attachPersona(s, id, card = null) {
  s.personaId = id;
  const known = personaCache.get(id);
  s.persona = known || card || null;
  s.personaState = known ? 'ready' : 'loading';
  if (!known) loadPersona(s);
}

async function loadPersona(s) {
  const id = s.personaId;
  s.personaState = 'loading';
  try {
    const detail = sanitizeDetail(await backend.persona(id));
    if (!detail || detail.id !== id) throw new ApiError('not_found');
    personaCache.set(id, detail);
    s.persona = detail;
    s.personaState = 'ready';
    // A chat saved before the name was known: save it again with the name.
    if (s.convoId && convos.list().some((c) => c.id === s.convoId && c.persona && !pk(c.persona.name))) {
      if (snapshot === s) persistConvo();
    }
  } catch (err) {
    s.personaState = err instanceof ApiError && err.kind === 'not_found' ? 'missing' : 'error';
    s.personaError = err instanceof ApiError ? err : new ApiError('network');
  }
  if (snapshot !== s || !chat) return;
  if (s.personaState === 'missing') { renderThread(); return; }
  paintPersona();
  if (s.personaState === 'ready' && route.view === 'persona' && !s.turns.length) document.title = personaTitle(s);
}

/** Where focus goes after a question is sent from a control that goes away. */
function focusAfterSend(turn) {
  if (finePointer.matches) { composer.focus(); return; }
  const r = refs.get(turn.id);
  if (r) { r.q.setAttribute('tabindex', '-1'); r.q.focus({ preventScroll: true }); }
}

function recordToTurn(body, fallback = {}) {
  if (!body || typeof body !== 'object') return null;
  if (THREADS === null && Object.prototype.hasOwnProperty.call(body, 'turn')) THREADS = true; // a v3 record
  const id = typeof body.answer_id === 'string' && ID_RE.test(body.answer_id) ? body.answer_id : '';
  const turn = newTurn(String(body.q || fallback.q || '').slice(0, 500), { ch: 'all', from: '', to: '' });
  Object.assign(turn, {
    f: { ch: ['ko', 'en'].includes(body.channel) ? body.channel : 'all', from: body.from ? String(body.from).slice(0, 4) : '', to: body.to ? String(body.to).slice(0, 4) : '' },
    sources: sanitizeSources(body.sources),
    answer: String(body.answer || ''),
    followups: (Array.isArray(body.followups) ? body.followups : []).filter((x) => typeof x === 'string').map((x) => x.slice(0, 200)).slice(0, 3),
    answer_id: id,
    parent_id: typeof body.parent_id === 'string' && ID_RE.test(body.parent_id) ? body.parent_id : '',
    created_at: String(body.created_at || ''),
    quality: QUALITIES.has(body.quality) ? body.quality : '',
    phase: 'done',
    shared: true,
    persona_id: typeof body.persona_id === 'string' && PID_RE.test(body.persona_id) ? body.persona_id : '',
    personaCard: sanitizeCard(body.persona),
  });
  return turn.q ? turn : null;
}

/**
 * ?t=<share id>: a conversation someone shared. GET /api/threads takes minted
 * share ids only, so there is no fallback to /api/answers.
 * ?a=<answer id>: one answer. When this browser's recent chats hold that answer
 * inside a conversation, the turns up to it are restored from local data: each
 * stored answer id comes from /api/answers, and a turn whose answer is gone
 * keeps its question. /api/threads is never called with an answer id.
 */
let handoff = null; // answers already fetched, handed to the view a redirect opens

async function loadRecorded(r) {
  const hand = handoff && handoff.a === r.a && !r.th ? handoff : null;
  handoff = null;
  if (hand) {
    snapshot = { kind: 'thread', turns: [], convoId: hand.convoId, truncated: false, parentLink: '', local: hand.local, hand };
    if (r.view === 'persona') attachPersona(snapshot, r.ceo);
    const ph0 = newTurn(hand.turns[hand.turns.length - 1].q, NO_FILTERS);
    ph0.shared = !hand.local;
    snapshot.turns.push(ph0);
    renderThread();
    await fetchRecorded(snapshot, r);
    return;
  }
  const known = r.a ? convos.findByAnswer(r.a) : null;
  const at = known ? known.turns.findIndex((x) => x.a === r.a) : -1;
  // Keep writing to the same recent chat only when this is its newest saved turn.
  const same = known && at >= 0 && known.turns.slice(at + 1).every((x) => !x.a);
  snapshot = {
    kind: 'thread', turns: [], convoId: same ? known.id : convos.newId(), truncated: false, parentLink: '',
    local: known && at >= 0 ? known.turns.slice(0, at + 1) : null,
  };
  if (r.view === 'persona') attachPersona(snapshot, r.ceo);
  const ph = newTurn(r.q || (snapshot.local ? snapshot.local[at].q : '') || '…', r.view === 'persona' ? NO_FILTERS : r);
  ph.shared = !snapshot.local;
  snapshot.turns.push(ph);
  renderThread();
  await fetchRecorded(snapshot, r);
}

const LOCAL_FETCH = 3; // answers fetched at once when restoring a conversation

async function fetchRecorded(s, r) {
  const ph = s.turns[0];
  const ctrl = newController();
  const { signal } = ctrl;
  recordLoading = s;
  setBusyUi();
  ph.phase = 'loading';
  ph.stages = ['searching'];
  ph.missingKind = r.th ? 'thread' : 'answer';
  paintTurn(ph);
  try {
    let turns = [];
    let truncated = false;
    if (s.hand) {
      turns = s.hand.turns;
      truncated = s.hand.truncated;
    } else if (r.th) {
      const body = await backend.thread(r.th, signal);
      THREADS = true;
      const records = body && Array.isArray(body.turns) ? body.turns.slice(-10) : [];
      truncated = !!(body && body.truncated === true);
      turns = records.map((x) => recordToTurn(x, r)).filter(Boolean);
    } else if (s.local && s.local.length) {
      // Restore our own conversation from local data. The answer the URL
      // names must load; an earlier one that is gone keeps its question.
      const local = s.local;
      const got = new Array(local.length);
      for (let i = 0; i < local.length; i += LOCAL_FETCH) {
        await Promise.all(local.slice(i, i + LOCAL_FETCH).map(async (x, j) => {
          const k = i + j;
          if (!x.a) { got[k] = null; return; }
          try {
            got[k] = await backend.answer(x.a, signal);
          } catch (err) {
            if (k === local.length - 1 || (err && err.name === 'AbortError')) throw err;
            got[k] = null;
          }
        }));
      }
      turns = local.map((x, k) => {
        const turn = got[k] ? recordToTurn(got[k], { q: x.q }) : goneTurn(x.q);
        if (turn) turn.shared = false;
        return turn;
      }).filter(Boolean);
    } else {
      turns = [recordToTurn(await backend.answer(r.a, signal), r)].filter(Boolean);
    }
    if (snapshot !== s) return;
    if (!turns.length || turns[turns.length - 1].phase !== 'done') throw new ApiError('not_found');
    // One mode per conversation: the last answer decides (a persona, or none).
    // An answer given in a persona chat belongs to that persona's view, and a
    // normal answer never shows as a persona's reply.
    // In a persona's view the answer must be that persona's: a normal answer
    // moves to the normal answer view, another persona's is refused. In the
    // answer view, a single persona answer moves to its persona's view; a
    // shared thread (?t=) takes its persona from its turns.
    const pid = turns[turns.length - 1].persona_id || '';
    const moveTo = route.view === 'persona'
      ? (pid === s.personaId ? null : pid ? 'refuse' : 'answer')
      : (pid && !r.th ? 'persona' : null);
    if (moveTo) {
      if (moveTo === 'refuse' || s.hand || r.th || !r.a) throw new ApiError('not_found');
      handoff = { a: r.a, turns, truncated, convoId: s.convoId, local: s.local };
      go(moveTo === 'persona' ? { view: 'persona', ceo: pid, a: r.a } : { view: 'answer', a: r.a }, { replace: true });
      return;
    }
    // Every earlier turn must be of the same mode: a shared thread that mixes
    // them is refused; in our own restored chat, such a turn keeps only its question.
    if (turns.some((x) => x.phase === 'done' && (x.persona_id || '') !== pid)) {
      if (r.th) throw new ApiError('not_found');
      turns = turns.map((x) => (x.phase === 'done' && (x.persona_id || '') !== pid ? goneTurn(x.q) : x));
    }
    if (pid && !s.personaId) attachPersona(s, pid, turns[turns.length - 1].personaCard);
    else if (pid && !s.persona) s.persona = turns.map((x) => x.personaCard).find(Boolean) || null;
    s.turns = turns;
    s.truncated = truncated;
    s.parentLink = '';
    const last = turns[turns.length - 1];
    document.title = `${last.q} · ${t('brand')}`;
    renderThread();
    if (!chat) return; // an unknown persona without answers: its notice is up
    pinned = false;
    announce(t('srDone', last.sources.length));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (snapshot !== s) return;
    if (err instanceof ApiError && ['rate_limited', 'network', 'busy', 'unavailable'].includes(err.kind) || (err instanceof ApiError && err.kind === 'http' && err.status >= 500)) {
      ph.phase = 'error';
      ph.error = err;
      ph.reload = true;
    } else {
      ph.phase = 'missing';
    }
    paintTurn(ph); // its notice is role=alert
  } finally {
    controllers.delete(ctrl);
    if (recordLoading === s) {
      recordLoading = null;
      setBusyUi();
      // Tools that wait for "not busy" (edit, regenerate, follow-ups).
      const last = s.turns[s.turns.length - 1];
      if (snapshot === s && last && refs.has(last.id) && last.phase === 'done') paintTurn(last);
    }
  }
}

/** A turn of our own conversation whose stored answer is gone: its question stays. */
function goneTurn(q) {
  const turn = newTurn(String(q || '').slice(0, 500), { ch: 'all', from: '', to: '' });
  turn.phase = 'gone';
  return turn;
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
async function askTurn(turn, { auto = false } = {}) {
  if (askCtrl) {
    // Another turn is still streaming: stop it cleanly so it settles as "stopped".
    if (askRef && askRef !== turn && inThread(askRef)) askRef.stopped = true;
    askCtrl.abort();
  }
  clearWait(turn);
  const ctrl = newController();
  askCtrl = ctrl;
  askRef = turn;
  const { signal } = ctrl;
  const stale = () => signal.aborted && !turn.stopped;
  const history = historyFor(turn);
  if (!auto) turn.retries = 0;
  Object.assign(turn, {
    phase: 'loading', sources: [], answer: '', followups: [], answer_id: '', search_q: '', parent_id: '',
    error: null, streamError: '', stopped: false, related: null, editing: false, quality: '', flags: [],
    stages: history ? STAGES.slice() : STAGES.slice(1), stage: history ? 'rewriting' : 'searching',
  });
  player.defineQueue(`rel-${turn.id}`, []);
  paintTurn(turn);
  setBusyUi();
  announce(stageText(turn.stage));
  const pid = inThread(turn) ? snapshot.personaId || '' : '';
  try {
    const handlers = {
      onStatus(stage) {
        if (stale() || !STAGES.includes(stage)) return;
        if (!turn.stages.includes(stage)) turn.stages = STAGES.filter((s) => s === stage || turn.stages.includes(s));
        turn.stage = stage;
        paintProgress(turn);
      },
      onMeta(m) {
        if (stale()) return;
        // meta.answer_id is provisional; only `done` decides whether the answer was saved.
        if (typeof m.search_q === 'string') { turn.search_q = m.search_q.slice(0, 300); paintBotMeta(turn); }
      },
      onSources(list) {
        if (stale()) return;
        turn.sources = sanitizeSources(list);
        turn.phase = 'streaming';
        turn.stage = 'generating';
        paintTurn(turn);
        player.defineQueue(`turn-${turn.id}`, turn.sources);
        if (!player.isPlaying()) player.cue(`turn-${turn.id}`);
        announce(stageText('generating'));
        followLatest();
      },
      onToken(text) {
        if (stale()) return;
        if (turn.phase === 'loading') { turn.phase = 'streaming'; turn.stage = 'generating'; paintTurn(turn); }
        turn.answer += text;
        scheduleAnswer(turn);
      },
      onQuality(qv) {
        if (stale()) return;
        turn.quality = QUALITIES.has(qv.quality) ? qv.quality : '';
        turn.flags = (Array.isArray(qv.flags) ? qv.flags : []).filter((x) => typeof x === 'string').map((x) => x.slice(0, 40)).slice(0, 24);
      },
      onFollowups(qs) {
        if (stale()) return;
        turn.followups = qs.filter((x) => typeof x === 'string' && x.trim()).map((x) => x.trim().slice(0, 200)).slice(0, 3);
      },
      onDone(d) {
        if (d && Object.prototype.hasOwnProperty.call(d, 'parent_id') && THREADS === null) THREADS = true;
        if (stale()) return;
        turn.answer_id = d && typeof d.answer_id === 'string' && ID_RE.test(d.answer_id) ? d.answer_id : '';
        turn.parent_id = d && typeof d.parent_id === 'string' && ID_RE.test(d.parent_id) ? d.parent_id : '';
      },
    };
    if (pid) await backend.personaAsk(pid, { q: turn.q, k: 8, history }, handlers, signal);
    else await backend.ask({ q: turn.q, k: 8, channel: turn.f.ch, from: F.filters ? turn.f.from : '', to: F.filters ? turn.f.to : '', history }, handlers, signal);
    if (signal.aborted && !turn.stopped) return;
    release();
    finishTurn(turn);
  } catch (err) {
    if (err && err.name === 'AbortError') {
      if (turn.stopped && inThread(turn)) { release(); turn.answer_id = ''; finishTurn(turn); }
      return;
    }
    if (stale()) return;
    release();
    const e = err instanceof ApiError ? err : new ApiError('network', String(err && err.message));
    turn.answer_id = ''; // nothing after an error is a saved answer
    if ((e.kind === 'stream' || e.kind === 'network') && (turn.answer || turn.sources.length)) {
      // Keep what already arrived and say the rest is missing.
      turn.streamError = e.code === 'llm_unavailable' ? t('errorLlm') : t('errorStream');
      turn.error = e;
      finishTurn(turn);
    } else {
      turn.phase = 'error';
      turn.error = e;
      paintTurn(turn); // its notice is role=alert: no extra announce()
      if ((e.kind === 'busy' || e.kind === 'rate_limited') && e.retryAfter) startWait(turn, e.retryAfter);
    }
  } finally {
    controllers.delete(ctrl);
    release();
    setBusyUi();
    // The final paint above ran after release(), so this turn already shows its
    // tools. Another turn may have become the last one meanwhile: refresh it.
    const last = snapshot && snapshot.kind === 'thread' ? snapshot.turns[snapshot.turns.length - 1] : null;
    if (last && last !== turn && refs.has(last.id)) {
      if (last.phase === 'done') paintTurn(last);
      else paintUser(last);
    }
  }
  function release() {
    if (askCtrl === ctrl) { askCtrl = null; askRef = null; setBusyUi(); }
  }
}

function finishTurn(turn) {
  if (!inThread(turn)) return;
  if (!turn.answer.trim() && !turn.sources.length && !turn.streamError && !turn.stopped && turn.quality !== 'no_evidence') {
    turn.phase = 'empty';
    paintTurn(turn);
    announce(t('emptyTitle'));
    return;
  }
  turn.phase = 'done';
  paintTurn(turn);
  if (turn.stopped) announce(t('stopped'));
  else if (turn.streamError) { /* its inline notice is role=alert */ }
  else if (personaBlocked(turn)) announce(`${t('srDone', turn.sources.length)} ${t('personaFlagTitle')}`);
  else if (turn.quality === 'no_evidence') announce(t('noEvidenceTitle'));
  else if (turn.quality === 'unverified' || turn.quality === 'partial') announce(`${t('srDone', turn.sources.length)} ${t(turn.quality === 'unverified' ? 'qualityUnverified' : 'qualityPartial')}`);
  else announce(t('srDone', turn.sources.length));
  followLatest();
  if (turn.answer_id) persistConvo();
  // Make the URL a permalink only when `done` said the answer was stored.
  const turns = snapshot && snapshot.kind === 'thread' ? snapshot.turns : [];
  const last = turns[turns.length - 1] === turn;
  if (last && turn.answer_id && F.share && !turn.stopped && !turn.streamError && isChatView()) {
    if (snapshot.personaId) retitleUrl({ view: 'persona', ceo: snapshot.personaId, a: turn.answer_id });
    else if (turns.length === 1) retitleUrl({ view: 'ask', q: turn.q, ch: turn.f.ch, from: turn.f.from, to: turn.f.to, a: turn.answer_id });
    else retitleUrl({ view: 'answer', a: turn.answer_id }); // own chat: ?a=, restored from local data
  }
}

function stopAsk() {
  if (!askRef || !askCtrl) return;
  askRef.stopped = true;
  askCtrl.abort();
}

const isAsking = () => !!askCtrl;
// One "busy" for everything that would start a question: an answer streaming,
// or a shared / recent thread still loading (a turn added now would be lost).
let recordLoading = null; // the thread snapshot whose turns are loading
const isBusy = () => !!askCtrl || (!!recordLoading && recordLoading === snapshot);
const inThread = (turn) => !!snapshot && snapshot.kind === 'thread' && snapshot.turns.includes(turn);
const isLastTurn = (turn) => !!snapshot && snapshot.kind === 'thread' && snapshot.turns[snapshot.turns.length - 1] === turn;

// --- busy / rate-limit countdowns -----------------------------------------
const waits = new Set();
function clearWait(turn) {
  if (turn.timer) { clearInterval(turn.timer); waits.delete(turn.timer); turn.timer = 0; }
  turn.waitUntil = 0;
}
function clearWaits() {
  for (const id of waits) clearInterval(id);
  waits.clear();
  if (snapshot && snapshot.kind === 'thread') for (const x of snapshot.turns) { x.timer = 0; x.waitUntil = 0; }
}
const waitLeft = (turn) => Math.max(0, Math.ceil((turn.waitUntil - Date.now()) / 1000));
const canAuto = (turn) => turn.error && turn.error.kind === 'busy' && turn.retries < 3;

function startWait(turn, secs) {
  clearWait(turn);
  turn.waitUntil = Date.now() + secs * 1000;
  paintTurn(turn);
  const [title] = noticeText(turn.error);
  announce(`${title}. ${waitLine(turn)}`);
  turn.timer = setInterval(() => {
    const r = refs.get(turn.id);
    const line = r && r.root.querySelector('.wait-line');
    if (waitLeft(turn) > 0) { if (line) line.textContent = waitLine(turn); return; }
    clearWait(turn);
    if (canAuto(turn) && turn.auto) {
      turn.retries += 1;
      askTurn(turn, { auto: true });
    } else {
      paintTurn(turn);
      announce(t('busyReady'));
    }
  }, 1000);
  waits.add(turn.timer);
}
function waitLine(turn) {
  const s = waitLeft(turn);
  if (!s) return t('busyReady');
  if (canAuto(turn) && turn.auto) return t('busyAutoWait', s);
  return turn.error && turn.error.kind === 'busy' ? t('busyWait', s) : t('rateWait', s);
}

/** Re-ask a turn from one of its own buttons; focus must not fall to <body>. */
function reask(turn) {
  if (isBusy() || !isLastTurn(turn)) return;
  pinned = true;
  askTurn(turn);
  focusAfterSend(turn);
}
/** Retry is offered on the last turn only: re-asking an earlier one would cut the stream after it. */
const canRetry = (turn) => turn.reload || isLastTurn(turn);

/** The inline error of a turn: a countdown for busy / rate limits, else a retry. */
function turnNotice(turn) {
  const e = turn.error;
  const retry = () => {
    if (!turn.reload) { reask(turn); return; }
    if (isBusy()) return;
    fetchRecorded(snapshot, route);
    const r = refs.get(turn.id);
    if (r) r.bot.focus({ preventScroll: true });
  };
  if (!(e && (e.kind === 'busy' || e.kind === 'rate_limited') && e.retryAfter)) {
    return notice(e, { onRetry: canRetry(turn) ? retry : null });
  }
  const [title] = noticeText(e);
  const waiting = waitLeft(turn) > 0;
  const btn = el('button', {
    type: 'button', class: 'btn btn-line', 'aria-disabled': waiting ? 'true' : null,
    onclick: () => { if (waitLeft(turn) > 0) return; reask(turn); },
  }, icon('retry'), el('span', { text: t('retry') }));
  const box = el('div', { class: 'notice notice-rate' },
    el('span', { class: 'notice-sign', 'aria-hidden': 'true' }, icon('clock')),
    el('div', { class: 'notice-text' },
      el('p', { class: 'notice-title', text: title }),
      el('p', { class: 'notice-body wait-line tnum', text: waitLine(turn) }),
      e.requestId ? el('p', { class: 'notice-id tnum', text: t('requestId', e.requestId) }) : null,
    ),
    el('div', { class: 'notice-actions' }, btn),
  );
  if (canAuto(turn)) {
    const cb = el('input', { type: 'checkbox', id: `auto-${turn.id}`, checked: turn.auto ? true : null });
    cb.addEventListener('change', () => {
      turn.auto = cb.checked;
      const line = box.querySelector('.wait-line');
      if (line) line.textContent = waitLine(turn);
    });
    box.querySelector('.notice-actions').append(el('span', { class: 'check' }, cb, el('label', { for: `auto-${turn.id}`, text: t('busyAuto') })));
  }
  return box;
}

// --- rendering ----------------------------------------------------------------
// The sticky composer covers the bottom of the viewport. Its height feeds
// scroll-padding-bottom, so a control that takes focus scrolls clear of it
// (WCAG 2.4.11), at 320px and at 200% zoom too.
const dockObserver = new ResizeObserver((entries) => {
  const e = entries[entries.length - 1];
  const h = Math.ceil(e.borderBoxSize && e.borderBoxSize[0] ? e.borderBoxSize[0].blockSize : e.target.getBoundingClientRect().height);
  document.documentElement.style.setProperty('--dock-h', `${h}px`);
});

function renderThread() {
  refs.clear();
  const hadFocus = document.activeElement === composer.textarea;
  const persona = !!snapshot.personaId;
  const closed = persona && snapshot.personaState === 'missing';
  if (closed && !snapshot.turns.some((x) => x.phase === 'done' || x.phase === 'loading')) { renderPersonaMissing(); return; }
  const log = el('div', { class: 'convo-log', role: 'log', 'aria-live': 'off', 'aria-label': t('convoLabel') });
  const bar = el('div', { class: 'convo-bar' });
  const panel = el('div', { class: 'convo-panel', id: 'recent-panel', hidden: true });
  const jump = el('button', { type: 'button', class: 'jump', hidden: true, onclick: jumpToLatest }, icon('down'), el('span', { text: t('jumpLatest') }));
  const wrap = el('section', { class: `convo${persona ? ' is-persona' : ''}`, 'aria-label': t('convoLabel') });
  // A persona chat opens with who you are talking to: the header carries the
  // chat tools and the disclaimer, which stays on screen next to the composer too.
  const head = persona ? el('header', { class: 'ph' }) : null;
  const empty = persona ? el('div', { class: 'p-empty' }) : null;
  const note = persona ? el('div', { class: 'dock-note', id: 'cmp-note' }) : null;
  chat = { wrap, log, bar, panel, jump, recentBtn: null, head, empty, note };
  snapshot.turns.forEach((turn) => log.append(turnShell(turn)));
  if (head) wrap.append(head, panel);
  else wrap.append(bar, panel);
  if (snapshot.truncated) wrap.append(el('p', { class: 'convo-note', text: t('threadTruncated') }));
  if (snapshot.parentLink) wrap.append(el('p', { class: 'convo-note' }, el('a', { class: 'text-link', href: buildUrl({ view: 'answer', th: snapshot.parentLink }), 'data-nav': true, text: t('parentLink') })));
  if (empty) wrap.append(empty);
  // A persona that is no longer published: its saved answers stay readable, but nobody can ask it.
  const dock = el('div', { class: 'dock' }, jump, closed ? null : composer.root, note);
  wrap.append(log, dock);
  dockObserver.disconnect();
  dockObserver.observe(dock);
  composer.textarea.setAttribute('aria-describedby', persona ? 'cmp-hint cmp-note' : 'cmp-hint');
  paintChatBar();
  content.replaceChildren(wrap);
  paintComposerLabel();
  if (persona) paintPersona();
  paintComposerChips();
  snapshot.turns.forEach((turn) => {
    paintTurn(turn);
    if (turn.sources.length) player.defineQueue(`turn-${turn.id}`, turn.sources);
    if (turn.related && turn.related.items.length) player.defineQueue(`rel-${turn.id}`, turn.related.items);
  });
  const last = snapshot.turns[snapshot.turns.length - 1];
  if (last && last.sources.length && !player.isPlaying()) player.cue(`turn-${last.id}`);
  player.refresh();
  setBusyUi();
  if (hadFocus) composer.focus();
  updateJump();
}

function paintComposerLabel() {
  const s = snapshot;
  const name = s && s.persona ? nameOf(s.persona) : '';
  if (name) composer.setLabel(t('personaCmpLabel', name), s.turns.length ? t('cmpPlaceholder') : t('personaCmpPlaceholder', name));
  else composer.setLabel(s && s.turns.length ? t('cmpLabelFollow') : t('cmpLabel'), t('cmpPlaceholder'));
}

/** Everything in a persona chat that depends on the profile: header, empty state, labels, disclaimer. */
function paintPersona() {
  const s = snapshot;
  if (!chat || !chat.head || !s || !s.personaId) return;
  const p = s.persona;
  const ready = s.personaState === 'ready' && p;
  const name = p ? nameOf(p) : '';
  // Header (rebuilt; focus on the back link or a bar button is handed back)
  const a = document.activeElement;
  const keepBack = !!(a && a.classList && a.classList.contains('ph-back') && chat.head.contains(a));
  const barButtons = () => Array.from(chat.bar.querySelectorAll('button'));
  const keepBar = a && chat.bar.contains(a) ? barButtons().indexOf(a) : -1;
  const keepHead = !!(a && a.id === 'ph-h');
  const idBlock = p
    ? el('div', { class: 'ph-id' },
      avatar(p, 'lg'),
      el('div', { class: 'ph-text' },
        el('h2', { class: 'ph-name', id: 'ph-h' }, el('span', { text: name }), ' ', aiTag()),
        companyRole(p) ? el('p', { class: 'ph-role', text: companyRole(p) }) : null,
        el('p', { class: 'ph-era' }, metaLine(eraText(p) ? el('span', { class: 'tnum', text: eraText(p) }) : null, ...channelBadges(p))),
        pk(p.tagline) ? el('p', { class: 'ph-tag', text: pk(p.tagline) }) : null))
    : el('div', { class: 'ph-id is-loading' },
      el('span', { class: 'av av-lg is-ghost', 'aria-hidden': 'true' }),
      el('div', { class: 'ph-text' },
        el('h2', { class: 'ph-name', id: 'ph-h' }, el('span', { class: s.personaState === 'error' ? '' : 'sr-only', text: s.personaState === 'error' ? t('ceoTitle') : t('personaLoading') })),
        s.personaState === 'error' ? null : el('span', { class: 'ghost-line short', 'aria-hidden': 'true' })));
  const goneBlock = s.personaState === 'missing'
    ? el('div', { class: 'ph-id' },
      el('span', { class: 'av av-lg', 'aria-hidden': 'true' }, el('span', { class: 'av-in', text: '?' })),
      el('div', { class: 'ph-text' },
        el('h2', { class: 'ph-name', id: 'ph-h' }, el('span', { text: p ? nameOf(p) : t('personaGoneTitle') }), ' ', aiTag()),
        el('p', { class: 'ph-role', text: t('personaGoneBody') })))
    : null;
  const back = el('a', { class: 'ph-back text-link', href: ceosHref(), 'data-nav': true }, icon('back'), el('span', { text: t('ceoOther') }));
  const rows = [back, el('div', { class: 'ph-row' }, goneBlock || idBlock, chat.bar)];
  if (s.personaState === 'error') rows.push(notice(s.personaError, { compact: true, onRetry: () => { loadPersona(s); paintPersona(); } }));
  // The disclaimer is always there: the person's own once their profile is in,
  // the general one while it loads, failed to load, or is no longer published.
  const live = s.personaState === 'missing' ? null : p;
  rows.push(disclaimerLine(live, { id: 'ph-note', cls: 'is-head' }));
  chat.head.replaceChildren(...rows);
  chat.note.replaceChildren(disclaimerLine(live, { cls: 'is-dock' }));
  // Answers: who is speaking
  for (const turn of s.turns) paintWho(turn);
  paintEmpty();
  paintComposerLabel();
  paintChatBar();
  if (keepBack) { const b = chat.head.querySelector('.ph-back'); if (b) b.focus(); }
  if (keepHead) { const h = $('#ph-h'); if (h) { h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); } }
  if (keepBar >= 0) { const b = barButtons()[keepBar]; if (b) b.focus(); }
  if (ready && !s.turns.length) {
    player.defineQueue('profile', profileQueue(p));
    if (!player.isPlaying()) player.cue('profile');
  } else if (ready) {
    player.defineQueue('profile', profileQueue(p));
  }
}

/** The empty persona chat: what to ask, and what they talked about. */
function paintEmpty() {
  const s = snapshot;
  if (!chat || !chat.empty) return;
  chat.empty.hidden = !!s.turns.length;
  if (s.turns.length) { chat.empty.replaceChildren(); return; }
  const p = s.persona;
  if (!p || s.personaState !== 'ready') {
    chat.empty.replaceChildren(el('div', { class: 'skeleton', 'aria-hidden': 'true' }, el('span'), el('span'), el('span')));
    return;
  }
  const name = nameOf(p);
  const starters = personaStarters(p);
  chat.empty.replaceChildren(
    el('h3', { class: 'p-lead', text: t('personaEmptyLead', name) }),
    el('p', { class: 'p-body', text: t('personaEmptyBody') }),
    starters.length ? el('div', { class: 'p-starters', role: 'group', 'aria-labelledby': 'p-st-h' },
      el('p', { class: 'follow-title', id: 'p-st-h', text: t('examplesLabel') }),
      el('ul', { class: 'follow-list', role: 'list' }, ...starters.map((q) => el('li', { class: 'follow-item' },
        el('button', { type: 'button', class: 'follow-chip', onclick: () => askFollowup(q) }, icon('arrow'), el('span', { text: q })),
        el('button', { type: 'button', class: 'follow-fill', title: t('followFill', q), onclick: () => composer.fill(q) },
          icon('edit'), el('span', { class: 'sr-only', text: t('followFill', q) })))))) : null,
    p.topics.length ? el('div', { class: 'p-topics', role: 'group', 'aria-labelledby': 'p-tp-h' },
      el('p', { class: 'follow-title', id: 'p-tp-h', text: t('profileTopics') }),
      el('ul', { class: 'pf-topics', role: 'list' }, ...p.topics.map((x) => el('li', { class: 'topic', text: pk(x) })))) : null,
  );
}

/** Starter questions in the UI language (else the other one). */
function personaStarters(p) {
  if (!p || !p.starters) return [];
  const own = p.starters[lang()];
  return (own && own.length ? own : p.starters.ko.length ? p.starters.ko : p.starters.en).slice(0, 4);
}

/** The speaker line and mark of one persona answer. */
function paintWho(turn) {
  const r = refs.get(turn.id);
  const s = snapshot;
  if (!r || !r.who || !s) return;
  const p = s.persona;
  const name = p ? nameOf(p) : '';
  r.who.replaceChildren(...(name ? [el('span', { class: 'bot-name', text: name }), aiTag()] : s.personaId ? [aiTag()] : []));
  r.mark.replaceChildren(...(p ? [el('span', { class: 'av-in', text: initials(name) })] : []));
  r.bot.setAttribute('aria-label', name ? t('personaMsgBot', name) : s.personaId ? t('personaMsgBotGeneric') : t('msgBot'));
}

/** A persona chat whose person is no longer published: read-only. */
const personaClosed = () => !!(snapshot && snapshot.kind === 'thread' && snapshot.personaId && snapshot.personaState === 'missing');

function renderPersonaMissing() {
  chat = null;
  dockObserver.disconnect();
  content.replaceChildren(el('section', { class: 'persona-missing', 'aria-labelledby': 'pm-h' },
    el('div', { class: 'notice notice-empty' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '?' }),
      el('div', { class: 'notice-text' },
        el('h2', { class: 'notice-title', id: 'pm-h', text: t('personaMissing') }),
        el('p', { class: 'notice-body', text: t('personaMissingBody') })),
      el('a', { class: 'btn btn-line', href: ceosHref(), 'data-nav': true }, icon('grid'), el('span', { text: t('personaToList') })))));
  document.title = `${t('personaMissing')} · ${t('brand')}`;
}

// --- the profile sheet ----------------------------------------------------------
let profileDlg = null;
let profileOpener = null;
function openProfile(opener) {
  const s = snapshot;
  const p = s && s.persona;
  if (!p || s.personaState !== 'ready') return;
  if (!profileDlg) {
    profileDlg = el('dialog', { class: 'sheet', id: 'profile', 'aria-labelledby': 'pf-h' });
    document.body.append(profileDlg);
    // Playing a moment or following a link leaves the sheet: the moment plays in the docked player.
    profileDlg.addEventListener('click', (e) => {
      if (e.target === profileDlg || e.target.closest('[data-play-key], a[data-nav]')) profileDlg.close();
    });
    profileDlg.addEventListener('close', () => {
      const back = profileOpener;
      profileOpener = null;
      profileDlg.replaceChildren();
      if (back && document.contains(back)) back.focus({ preventScroll: true });
    });
  }
  player.defineQueue('profile', profileQueue(p));
  profileDlg.replaceChildren(
    el('div', { class: 'sheet-bar' },
      el('p', { class: 'sheet-label', text: t('profileOpen') }),
      el('button', { type: 'button', class: 'tool-btn', 'aria-label': t('close'), onclick: () => profileDlg.close() }, icon('close'))),
    el('div', { class: 'sheet-body' }, ...profileContent(p, { videoHref: (id) => videoHref(id), queue: 'profile', headingId: 'pf-h' })),
  );
  profileOpener = opener;
  if (typeof profileDlg.showModal === 'function') profileDlg.showModal();
  else profileDlg.setAttribute('open', '');
  const h = $('#pf-h');
  if (h) h.focus({ preventScroll: true });
  player.refresh();
}

function paintChatBar() {
  if (!chat) return;
  const n = convos.list().length;
  const open = !chat.panel.hidden && n > 0;
  chat.recentBtn = n ? el('button', {
    type: 'button', class: 'btn btn-quiet', 'aria-expanded': String(open), 'aria-controls': 'recent-panel',
    onclick: () => {
      chat.panel.hidden = !chat.panel.hidden;
      paintChatBar();
      chat.recentBtn.focus();
    },
  }, icon('clock'), el('span', { text: t('recentTitle') }), el('span', { class: 'sr-only', text: ' ' }), el('span', { class: 'count tnum', text: String(n) })) : null;
  const s = snapshot;
  const profile = s && s.personaId ? el('button', {
    type: 'button', class: 'btn btn-line', 'aria-haspopup': 'dialog', 'data-profile': true,
    'aria-disabled': s.personaState === 'ready' ? null : 'true',
    onclick: (e) => openProfile(e.currentTarget),
  }, icon('person'), el('span', { text: t('profileOpen') })) : null;
  const cmp = s && s.personaId && F.viz ? el('a', {
    class: 'btn btn-quiet', href: `?viz=compare&ids=${encodeURIComponent(s.personaId)}`, 'data-nav': true,
  }, icon('grid'), el('span', { text: t('compareWith') })) : null;
  chat.bar.replaceChildren(...[
    profile,
    cmp,
    chat.recentBtn,
    el('button', { type: 'button', class: 'btn btn-line', onclick: newChat }, icon('plus'), el('span', { text: t('newChat') })),
  ].filter(Boolean));
  if (!n) chat.panel.hidden = true;
  chat.panel.replaceChildren(...(open ? [recentSection({ where: 'chat' })].filter(Boolean) : []));
}

function newChat() {
  if (isAsking()) stopAsk();
  // Inside a persona, a new chat stays with the same person.
  if (snapshot && snapshot.personaId && snapshot.personaState !== 'missing') {
    go({ view: 'persona', ceo: snapshot.personaId });
    composer.focus();
    return;
  }
  go({ view: 'home', ch: route.ch, from: route.from, to: route.to });
  input.focus();
}

/** Non-default band filters, shown above the composer: they apply to the next question. */
function paintComposerChips() {
  if (snapshot && snapshot.personaId) { composer.setChips([]); return; } // no channel / period filters in a persona chat
  const f = currentFilters();
  const chips = filterChips(f);
  composer.setChips(chips.length ? [el('span', { class: 'cmp-chips-label', text: t('cmpFilters') }), ...joinWithDots(chips)] : []);
}

function turnShell(turn) {
  const root = el('article', { class: 'turn', id: `turn-${turn.id}`, 'aria-labelledby': `turn-${turn.id}-q` });
  const r = {
    root,
    q: el('h2', { class: 'turn-q', id: `turn-${turn.id}-q` }),
    userMeta: el('p', { class: 'turn-meta' }),
    userTools: el('div', { class: 'user-tools' }),
    editBox: el('div', { class: 'edit-box', hidden: true }),
    bot: el('div', { class: 'msg msg-bot', tabindex: '-1', role: 'group', 'aria-label': t('msgBot') }),
    progress: el('div', { class: 'progress', 'aria-hidden': 'true' }),
    botMeta: el('p', { class: 'bot-meta' }),
    body: el('div', { class: 'answer-body', 'aria-busy': 'false' }),
    alert: el('div', { class: 'turn-alert' }),
    note: el('p', { class: 'answer-note', text: t('answerNote') }),
    actions: el('div', { class: 'turn-actions' }),
    // Groups, not landmarks: every turn has them, and landmark names would repeat.
    route: el('div', { class: 'route', role: 'group', 'aria-labelledby': `turn-${turn.id}-route` }),
    related: el('div', { class: 'related', role: 'group', 'aria-labelledby': `turn-${turn.id}-rel` }),
    follow: el('div', { class: 'followups', role: 'group', 'aria-labelledby': `turn-${turn.id}-fu` }),
    frame: 0,
  };
  refs.set(turn.id, r);
  // Persona answers are labelled with who is speaking and the "AI 재구성" tag.
  const persona = !!(snapshot && snapshot.personaId);
  r.mark = el('span', { class: `bot-mark${persona ? ' is-persona' : ''}`, 'aria-hidden': 'true' });
  r.who = persona ? el('p', { class: 'bot-who' }) : null;
  r.bot.append(
    r.mark,
    el('div', { class: 'bot-main' }, r.who, r.progress, r.botMeta, r.body, r.alert, r.note, r.actions, r.route, r.related, r.follow),
  );

  root.append(
    el('div', { class: 'msg msg-user' },
      el('div', { class: 'bubble' }, el('span', { class: 'sr-only', text: `${t('msgYou')}: ` }), r.q, r.editBox),
      r.userMeta, r.userTools),
    r.bot,
  );
  if (persona) paintWho(turn);
  return root;
}

function paintUser(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  r.q.textContent = turn.q;
  const meta = [];
  if (turn.shared) meta.push(el('span', { class: 'chip-shared', text: turn.created_at ? t('sharedAt', formatDate(turn.created_at.slice(0, 10))) : t('sharedAnswer') }));
  meta.push(...filterChips(turn.f));
  r.userMeta.replaceChildren(...joinWithDots(meta));
  r.userMeta.hidden = !meta.length;
  const tools = [];
  if (isLastTurn(turn) && !isBusy() && !turn.editing && turn.phase !== 'missing' && turn.phase !== 'loading' && !personaClosed()) {
    tools.push(el('button', { type: 'button', class: 'btn btn-quiet btn-sm', 'data-edit': turn.id, onclick: () => startEdit(turn) }, icon('edit'), el('span', { text: t('edit') })));
  }
  if (F.v2 && turn.q && turn.phase !== 'missing' && !(snapshot && snapshot.personaId)) {
    tools.push(el('a', { class: 'text-link', href: buildUrl({ view: 'search', q: turn.q, ch: turn.f.ch, from: turn.f.from, to: turn.f.to, p: 1 }), 'data-nav': true, text: t('asSearch') }));
  }
  r.userTools.replaceChildren(...tools);
  r.userTools.hidden = !tools.length;
  r.q.hidden = turn.editing;
  r.editBox.hidden = !turn.editing;
}

function startEdit(turn) {
  if (isBusy()) return;
  turn.editing = true;
  const r = refs.get(turn.id);
  const ta = el('textarea', { id: `edit-${turn.id}`, class: 'edit-input', rows: '2', maxlength: '500' });
  ta.value = turn.q;
  const cancel = () => {
    turn.editing = false;
    paintUser(turn);
    const b = r.userTools.querySelector('[data-edit]');
    if (b) b.focus();
  };
  const send = () => {
    const q = ta.value.trim().slice(0, 500);
    if (!q) { ta.focus(); return; }
    turn.editing = false;
    turn.q = q;
    document.title = `${q} · ${t('brand')}`;
    pinned = true;
    askTurn(turn);
    focusAfterSend(turn);
  };
  let composing = false;
  ta.addEventListener('compositionstart', () => { composing = true; });
  ta.addEventListener('compositionend', () => { composing = false; });
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); cancel(); return; }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !composing && e.keyCode !== 229) { e.preventDefault(); send(); }
  });
  r.editBox.replaceChildren(
    el('form', { class: 'edit-form', novalidate: true, onsubmit: (e) => { e.preventDefault(); send(); } },
      el('label', { class: 'sr-only', for: ta.id, text: t('editLabel') }),
      ta,
      el('div', { class: 'edit-actions' },
        el('button', { type: 'button', class: 'btn btn-quiet btn-sm', onclick: cancel }, el('span', { text: t('editCancel') })),
        el('button', { type: 'submit', class: 'pill' }, el('span', { text: t('editSend') })),
      ),
    ),
  );
  paintUser(turn);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

function paintBotMeta(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  const show = turn.search_q && turn.search_q !== turn.q;
  r.botMeta.replaceChildren(...(show ? [el('span', { class: 'chip-rewrite', text: t('searchedAs', turn.search_q) })] : []));
  r.botMeta.hidden = !show;
}

function paintProgress(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  const busy = turn.phase === 'loading' || turn.phase === 'streaming';
  r.progress.hidden = !busy;
  if (!busy) { r.progress.replaceChildren(); return; }
  const here = turn.stages.indexOf(turn.stage);
  r.progress.replaceChildren(
    el('span', { class: 'prog-dots' }, ...turn.stages.map((s, i) => el('span', { class: `prog-dot${i < here ? ' is-done' : i === here ? ' is-here' : ''}` }))),
    el('span', { class: 'prog-label', text: stageText(turn.stage) }),
  );
}

function paintTurn(turn) {
  const r = refs.get(turn.id);
  if (!r) return;
  r.root.dataset.phase = turn.phase;
  paintUser(turn);
  paintBotMeta(turn);
  paintProgress(turn);
  r.note.hidden = true;
  r.alert.replaceChildren();
  r.actions.replaceChildren();
  r.follow.replaceChildren();
  r.follow.hidden = true;
  r.related.replaceChildren();
  r.related.hidden = true;

  if (turn.phase === 'missing') {
    clearRoute(r);
    r.body.replaceChildren();
    r.alert.append(el('div', { class: 'notice notice-error', role: 'alert' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '?' }),
      el('div', { class: 'notice-text' },
        el('p', { class: 'notice-title', text: t(turn.missingKind === 'thread' ? 'sharedThreadMissing' : 'sharedMissing') }),
        el('p', { class: 'notice-body', text: t(turn.missingKind === 'thread' ? 'sharedThreadMissingBody' : 'sharedMissingBody') }),
      ),
      snapshot && snapshot.personaId
        ? el('button', { type: 'button', class: 'btn btn-line', onclick: () => go({ view: 'persona', ceo: snapshot.personaId, q: route.q || '' }) }, icon(route.q ? 'retry' : 'plus'), el('span', { text: route.q ? t('askAgain') : t('newChat') }))
        : route.q ? el('button', { type: 'button', class: 'btn btn-line', onclick: () => go({ ...route, view: 'ask', a: '', th: '' }) }, icon('retry'), el('span', { text: t('askAgain') })) : null,
    ));
    r.q.textContent = route.q || t('sharedAnswer');
    return;
  }
  if (turn.phase === 'error') {
    if (turn.sources.length) paintRoute(turn); else clearRoute(r);
    r.body.replaceChildren();
    r.alert.append(turnNotice(turn));
    return;
  }
  if (turn.phase === 'empty') {
    clearRoute(r);
    r.body.replaceChildren();
    r.alert.append(notice(null));
    return;
  }
  if (turn.phase === 'gone') {
    clearRoute(r);
    r.body.replaceChildren();
    r.alert.append(el('p', { class: 'turn-gone', text: t('turnGone') }));
    return;
  }

  paintAnswer(turn);
  paintRoute(turn);
  if (turn.phase === 'done') {
    r.note.hidden = !turn.answer.trim() || turn.quality === 'no_evidence';
    paintQuality(turn, r);
    paintActions(turn);
    paintRelated(turn);
    paintFollowups(turn);
  }
}

/**
 * The server's own check of the answer (v3 `event: quality`):
 *  - unverified / partial: a quiet note under the answer;
 *  - no_evidence: nothing in the videos backs an answer, so offer ways on:
 *    a few example questions (new chats) and the same question as a moment search.
 */
function paintQuality(turn, r) {
  if (turn.stopped || turn.streamError) return;
  if (personaBlocked(turn)) {
    // The server's persona check failed (e.g. a promise, a claim to be the real
    // person): the answer stays, under a warning that is hard to miss.
    r.alert.append(el('div', { class: 'quality-warn' },
      el('span', { class: 'quality-warn-sign', 'aria-hidden': 'true', text: '!' }),
      el('div', { class: 'notice-text' },
        el('p', { class: 'notice-title', text: t('personaFlagTitle') }),
        el('p', { class: 'notice-body', text: t('personaFlagBody') }))));
    return;
  }
  if (turn.quality === 'unverified' || turn.quality === 'partial') {
    r.alert.append(el('p', { class: `quality-note is-${turn.quality}` },
      icon('info'),
      el('span', { text: t(turn.quality === 'unverified' ? 'qualityUnverified' : 'qualityPartial') })));
    return;
  }
  if (turn.quality !== 'no_evidence') return;
  if (snapshot && snapshot.personaId) { paintPersonaNoEvidence(turn, r); return; }
  // Example questions only on the last turn, so they never cut a newer answer short.
  const others = isLastTurn(turn) ? exampleList().filter((q) => q.trim() !== turn.q.trim()).slice(0, 3) : [];
  r.alert.append(el('div', { class: 'no-evidence' },
    el('p', { class: 'notice-title', text: t('noEvidenceTitle') }),
    el('p', { class: 'notice-body', text: t('noEvidenceBody') }),
    el('a', {
      class: 'btn btn-line btn-sm', 'data-nav': true,
      href: buildUrl({ view: 'search', q: turn.q, ch: turn.f.ch, from: turn.f.from, to: turn.f.to, p: 1 }),
    }, icon('search'), el('span', { text: t('noEvidenceSearch') })),
    others.length ? el('p', { class: 'follow-title', text: t('noEvidenceTry') }) : null,
    others.length ? el('ul', { class: 'follow-list', role: 'list' }, ...others.map((q) => el('li', { class: 'follow-item' },
      el('button', { type: 'button', class: 'follow-chip', onclick: () => { if (!isBusy()) go({ view: 'ask', q, ch: turn.f.ch, from: turn.f.from, to: turn.f.to }, { focus: 'content' }); } },
        icon('arrow'), el('span', { text: q })))))
      : null,
  ));
}

/**
 * A persona's honest "I never talked about that": the in-character answer is
 * the text above; here, questions their interviews can answer (asked in this
 * chat) and the same question across every video.
 */
function paintPersonaNoEvidence(turn, r) {
  const p = snapshot.persona;
  const name = p ? nameOf(p) : '';
  const others = isLastTurn(turn) && !personaClosed() ? personaStarters(p).filter((q) => q.trim() !== turn.q.trim()).slice(0, 3) : [];
  r.alert.append(el('div', { class: 'no-evidence is-persona' },
    el('p', { class: 'notice-title', text: name ? t('personaNoEvTitle', name) : t('noEvidenceTitle') }),
    el('p', { class: 'notice-body', text: t('personaNoEvBody') }),
    p && p.topics.length ? el('ul', { class: 'pf-topics', role: 'list', 'aria-label': t('profileTopics') }, ...p.topics.map((x) => el('li', { class: 'topic', text: pk(x) }))) : null,
    el('a', { class: 'btn btn-line btn-sm', 'data-nav': true, href: buildUrl({ view: 'search', q: turn.q, ch: 'all', from: '', to: '', p: 1 }) },
      icon('search'), el('span', { text: t('personaNoEvSearch') })),
    others.length ? el('p', { class: 'follow-title', text: t('personaNoEvTry') }) : null,
    others.length ? el('ul', { class: 'follow-list', role: 'list' }, ...others.map((q) => el('li', { class: 'follow-item' },
      el('button', { type: 'button', class: 'follow-chip', onclick: () => askFollowup(q) }, icon('arrow'), el('span', { text: q }))))) : null,
  ));
}

/** Remember which control had focus so a repaint can hand it back. */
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
    r.body.replaceChildren(el('div', { class: 'skeleton', 'aria-hidden': 'true' }, el('span'), el('span'), el('span')));
    return;
  }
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
      el('div', { class: 'notice-text' },
        el('p', { class: 'notice-title', text: turn.streamError }),
        turn.error && turn.error.requestId ? el('p', { class: 'notice-id tnum', text: t('requestId', turn.error.requestId) }) : null,
      ),
      canRetry(turn) ? el('button', { type: 'button', class: 'btn btn-line', onclick: () => reask(turn) }, icon('retry'), el('span', { text: t('retry') })) : null,
    ));
  }
  if (turn.stopped && !busy) r.body.append(el('p', { class: 'answer-stopped', text: t('stopped') }));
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
  // One DOM update per frame, however many tokens arrived in between.
  r.frame = requestAnimationFrame(() => { paintAnswer(turn); followLatest(); });
}

function clearRoute(r) {
  r.route.replaceChildren();
  r.route.hidden = true;
  r.routeFor = null;
}

/** A compact, horizontally scrolling strip of moment cards. */
function momentCard(s, queue, { numbered, turnId = '', vq = '' }) {
  const out = YT_ID.test(s.video_id) && !MOCK;
  const lg = langOf(s.channel);
  return el('li', { class: `mcard line-${chCode(s.channel)}${numbered ? '' : ' is-related'}`, id: numbered && turnId ? `turn-${turnId}-src-${s.n}` : null },
    el('button', { type: 'button', class: 'mcard-hit', 'data-play-key': momentKey(s), 'data-queue': queue },
      el('span', { class: 'sr-only', text: numbered ? `${t('play')} ${s.n}: ` : `${t('play')} ${clock(s.start)}: ` }),
      el('span', { class: 'mcard-top' },
        numbered ? disc(s.n, s.channel) : el('span', { class: 'mcard-play', 'aria-hidden': 'true' }, icon('play')),
        el('span', { class: 'mcard-time tnum', text: range(s) }),
      ),
      el('span', { class: 'mcard-title', lang: lg, text: s.title }),
      s.snippet ? el('span', { class: 'mcard-snippet', lang: lg, text: s.snippet }) : null,
    ),
    el('p', { class: 'mcard-foot' },
      metaLine(lineBadge(s.channel), formatDate(s.upload_date)),
      F.v2 ? el('a', { href: videoHref(s.video_id, { t: s.start, vq }), 'data-nav': true, class: 'text-link' }, el('span', { text: t('videoPage') })) : null,
      out ? el('a', { href: watchUrl(s.video_id, s.start), target: '_blank', rel: 'noopener noreferrer', class: 'text-link', 'aria-label': t('openYTAria', s.title) }, el('span', { text: t('openYT') }), icon('out')) : null,
    ),
  );
}

/** Pointer-only scroll arrows for a strip (keyboard users Tab through the cards). */
function stripNav(strip) {
  const nudge = (dir) => strip.scrollBy({ left: dir * Math.max(240, strip.clientWidth * 0.8), behavior: scrollBehavior() });
  return el('span', { class: 'strip-nav', 'aria-hidden': 'true' },
    el('button', { type: 'button', tabindex: '-1', class: 'strip-btn', onclick: () => nudge(-1) }, icon('prev')),
    el('button', { type: 'button', tabindex: '-1', class: 'strip-btn', onclick: () => nudge(1) }, icon('next')),
  );
}

/** The cited moments are built once per source list; only the heading changes after. */
function paintRoute(turn) {
  const r = refs.get(turn.id);
  if (!turn.sources.length) { clearRoute(r); return; }
  const title = t('sourcesTitle', turn.sources.length);
  if (r.routeFor === turn.sources && r.routeLang === lang()) {
    const h = r.route.querySelector('.route-title');
    if (h && h.textContent !== title) h.textContent = title;
    return;
  }
  r.routeFor = turn.sources;
  r.routeLang = lang();
  r.route.hidden = false;
  const strip = el('ol', { class: 'strip', role: 'list' }, ...turn.sources.map((s) => momentCard(s, `turn-${turn.id}`, { numbered: true, turnId: turn.id, vq: turn.search_q || turn.q })));
  const mark = focusMark(r.route);
  r.route.replaceChildren(
    el('div', { class: 'strip-head' }, el('h3', { class: 'route-title', id: `turn-${turn.id}-route`, text: title }), stripNav(strip)),
    strip,
  );
  focusRestore(r.route, mark);
}

// --- "관련 장면 더 보기": /api/search?q=<search_q> beyond the cited moments ---
const REL_K = 6;
function paintRelated(turn) {
  const r = refs.get(turn.id);
  if (!r || turn.phase !== 'done' || !F.v2 || !turn.sources.length) return;
  const rel = turn.related;
  const mark = focusMark(r.related);
  r.related.hidden = false;
  if (!rel || (!rel.items.length && rel.phase !== 'none')) {
    r.related.replaceChildren(el('button', {
      type: 'button', class: 'btn btn-line btn-sm', 'aria-disabled': rel && rel.phase === 'loading' ? 'true' : null,
      onclick: () => loadRelated(turn),
    }, icon('search'), el('span', { text: rel && rel.phase === 'loading' ? t('loading') : t('relatedMore') })),
    el('h3', { class: 'sr-only', id: `turn-${turn.id}-rel`, text: t('relatedTitle') }));
    if (rel && rel.phase === 'error') r.related.append(el('p', { class: 'rel-note', role: 'status', text: t('errorTitle') }));
    focusRestore(r.related, mark);
    return;
  }
  const strip = el('ol', { class: 'strip is-related', role: 'list' }, ...rel.items.map((s) => momentCard(s, `rel-${turn.id}`, { numbered: false, vq: turn.search_q || turn.q })));
  const count = rel.total !== null ? (rel.capped ? t('relatedCountCapped', rel.items.length) : t('relatedCount', rel.items.length, rel.total)) : '';
  const tail = rel.next !== null
    ? el('button', { type: 'button', class: 'btn btn-line btn-sm', 'aria-disabled': rel.phase === 'loading' ? 'true' : null, onclick: () => loadRelated(turn) },
      el('span', { text: rel.phase === 'loading' ? t('loading') : t('relatedNext') }))
    : el('p', { class: 'rel-note', text: t('relatedNone') });
  r.related.replaceChildren(
    el('div', { class: 'strip-head' },
      el('h3', { class: 'route-title', id: `turn-${turn.id}-rel`, text: t('relatedTitle') }),
      count ? el('span', { class: 'strip-count tnum', text: count }) : null,
      stripNav(strip)),
    strip,
    el('div', { class: 'rel-tail' }, tail),
  );
  focusRestore(r.related, mark);
}

async function loadRelated(turn) {
  if (turn.related && turn.related.phase === 'loading') return;
  const rel = turn.related || (turn.related = { items: [], next: 0, total: null, capped: false, phase: 'idle' });
  if (rel.next === null) return;
  rel.phase = 'loading';
  paintRelated(turn);
  const s = snapshot;
  const ctrl = newController();
  const known = new Set([...turn.sources, ...rel.items].map(momentKey));
  const before = rel.items.length;
  try {
    // Skip pages that only repeat moments already shown (the cited ones come first).
    for (let tries = 0; tries < 3 && rel.next !== null && rel.items.length === before; tries += 1) {
      const offset = rel.next;
      const body = await backend.search({ q: turn.search_q || turn.q, k: REL_K, offset, channel: turn.f.ch, from: F.filters ? turn.f.from : '', to: F.filters ? turn.f.to : '' }, ctrl.signal);
      if (snapshot !== s) return;
      const v3 = typeof body.total === 'number' && Object.prototype.hasOwnProperty.call(body, 'next_offset');
      const list = (Array.isArray(body.results) ? body.results : []).map((x, i) => sanitizeSource(x, offset + i + 1)).filter(Boolean);
      for (const m of list) if (!known.has(momentKey(m))) { known.add(momentKey(m)); rel.items.push(m); }
      if (v3) {
        rel.next = Number.isInteger(body.next_offset) ? body.next_offset : null;
        rel.total = body.total;
        rel.capped = body.total_capped === true;
      } else {
        rel.next = body.has_more === true && offset + REL_K <= 50 ? offset + REL_K : null; // v2: offset ≤ 50
      }
    }
    rel.phase = rel.items.length ? 'done' : 'none';
    player.defineQueue(`rel-${turn.id}`, rel.items);
    paintRelated(turn);
    const added = rel.items.length - before;
    if (added > 0) {
      announce(t('srMoreLoaded', added));
      const r = refs.get(turn.id);
      const first = r && r.related.querySelectorAll('.mcard-hit')[before];
      if (first) { first.focus({ preventScroll: true }); first.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: scrollBehavior() }); }
    } else {
      announce(t('relatedNone'));
      const r = refs.get(turn.id);
      const note = r && r.related.querySelector('.rel-note');
      if (note) { note.setAttribute('tabindex', '-1'); note.focus(); }
    }
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    rel.phase = rel.items.length ? 'done' : 'error';
    paintRelated(turn);
    toast(t('errorTitle'));
  } finally {
    controllers.delete(ctrl);
  }
}

function paintActions(turn) {
  const r = refs.get(turn.id);
  const regen = isLastTurn(turn) && !isBusy() && !personaClosed()
    ? el('button', { type: 'button', class: 'btn btn-quiet btn-sm', onclick: () => reask(turn) }, icon('retry'), el('span', { text: t('regenerate') }))
    : null;
  // Stopped before anything arrived: regenerating is the only useful action.
  if (!turn.answer.trim() && !turn.sources.length) { if (regen) r.actions.append(regen); return; }
  if (turn.answer.trim()) {
    r.actions.append(el('button', { type: 'button', class: 'btn btn-quiet btn-sm', onclick: async () => {
      const ok = await copyText(answerAsText(turn));
      toast(ok ? t('copiedText') : t('copyFailed'));
    } }, icon('copy'), el('span', { text: t('copyText') })));
  }
  if (F.share && turn.answer_id && !turn.stopped && !turn.streamError) r.actions.append(...shareControls(turn, r));
  if (regen) r.actions.append(regen);
}

/**
 * Sharing has an explicit scope. "이 답변만" (?a=<answer id>) is the default and
 * the only option for a first turn. "대화 전체" is offered for a later turn on a
 * server with threads: POST /api/threads mints a share id, and the link is
 * ?t=<share id>. A plain answer id never opens the earlier turns.
 */
function shareControls(turn, r) {
  const before = snapshot && snapshot.kind === 'thread' ? snapshot.turns.indexOf(turn) : 0;
  const copyAnswer = async () => {
    const ok = await copyText(permalink(turn));
    toast(ok ? t('copiedLink') : t('copyFailed'));
  };
  if (before <= 0 || THREADS !== true) {
    return [el('button', { type: 'button', class: 'btn btn-quiet btn-sm', onclick: copyAnswer }, icon('link'), el('span', { text: t('copyLink') }))];
  }
  const pid = `share-${turn.id}`;
  const panel = el('div', { class: 'share-panel', id: pid, hidden: true });
  const toggle = el('button', {
    type: 'button', class: 'btn btn-quiet btn-sm', 'aria-expanded': 'false', 'aria-controls': pid,
    onclick: () => {
      const open = panel.hidden;
      panel.hidden = !open;
      toggle.setAttribute('aria-expanded', String(open));
      if (open) { const first = panel.querySelector('input:checked'); if (first) first.focus(); }
    },
  }, icon('link'), el('span', { text: t('share') }));
  const opt = (value, label, hint) => {
    const id = `${pid}-${value}`;
    const hid = hint ? `${id}-hint` : null;
    return el('div', { class: 'share-opt' },
      el('input', { type: 'radio', name: pid, id, value, checked: value === 'answer' ? true : null, 'aria-describedby': hid }),
      el('label', { for: id }, el('span', { class: 'share-label', text: label }), hint ? el('span', { class: 'share-hint', id: hid, text: hint }) : null));
  };
  const error = el('p', { class: 'share-error', role: 'alert' });
  const close = () => {
    panel.hidden = true;
    toggle.setAttribute('aria-expanded', 'false');
    toggle.focus();
  };
  const copyBtn = el('button', { type: 'button', class: 'pill', onclick: async () => {
    if (copyBtn.getAttribute('aria-disabled') === 'true') return;
    error.textContent = '';
    const v = panel.querySelector('input:checked');
    if (!v || v.value !== 'thread') { await copyAnswer(); close(); return; }
    copyBtn.setAttribute('aria-disabled', 'true');
    try {
      const body = await backend.createThread(turn.answer_id);
      const tid = body && typeof body.thread_id === 'string' && THREAD_RE.test(body.thread_id) ? body.thread_id : '';
      if (!tid) throw new ApiError('http', 'bad thread id');
      const ok = await copyText(shareUrl('t', tid));
      toast(ok ? t('copiedThread') : t('copyFailed'));
      close();
    } catch (err) {
      // The single-answer link still works; say so where the choice was made.
      error.textContent = t('shareThreadFailed');
      const ans = panel.querySelector('input[value="answer"]');
      if (ans) ans.focus();
    } finally {
      copyBtn.removeAttribute('aria-disabled');
    }
  } }, icon('copy'), el('span', { text: t('shareCopy') }));
  panel.append(
    el('fieldset', { class: 'share-scope' },
      el('legend', { class: 'share-legend', text: t('shareScope') }),
      opt('answer', t('shareAnswer'), t('shareAnswerHint')),
      opt('thread', t('shareThread'), t('shareThreadHint', before))),
    error,
    copyBtn,
  );
  return [toggle, panel];
}

/** A link to one stored answer (?a=; in a persona chat ?ceo=<id>&a=). */
function permalink(turn) {
  return shareUrl('a', turn.answer_id, snapshot && snapshot.personaId ? snapshot.personaId : '');
}
function shareUrl(key, id, ceo = '') {
  const p = new URLSearchParams();
  if (MOCK_PARAM) p.set('mock', MOCK_PARAM);
  if (ceo) p.set('ceo', ceo);
  p.set(key, id);
  return `${location.origin}${location.pathname}?${p}`;
}

function answerAsText(turn) {
  const p = snapshot && snapshot.persona;
  const lines = [`Q. ${turn.q}`, '', ...(p ? [`${nameOf(p)} (${t('aiTag')})`] : []), turn.answer.trim(), ''];
  if (p || (snapshot && snapshot.personaId)) lines.push(disclaimerText(p), '');
  if (turn.sources.length) {
    lines.push(`${t('sourcesBare')}:`);
    for (const s of turn.sources) lines.push(`[${s.n}] ${s.title} (${s.channel}, ${s.upload_date}) ${clock(s.start)} ${YT_ID.test(s.video_id) ? watchUrl(s.video_id, s.start) : ''}`.trim());
  }
  if (F.share && turn.answer_id) lines.push('', permalink(turn));
  return lines.join('\n');
}

function paintFollowups(turn) {
  const r = refs.get(turn.id);
  if (!isLastTurn(turn) || !turn.followups.length || isBusy() || personaClosed()) return;
  r.follow.hidden = false;
  r.follow.append(
    el('h3', { class: 'follow-title', id: `turn-${turn.id}-fu`, text: t('followupsTitle') }),
    el('ul', { class: 'follow-list', role: 'list' }, ...turn.followups.map((q) => el('li', { class: 'follow-item' },
      el('button', { type: 'button', class: 'follow-chip', onclick: () => askFollowup(q) }, icon('follow'), el('span', { text: q })),
      el('button', { type: 'button', class: 'follow-fill', title: t('followFill', q), onclick: () => composer.fill(q) },
        icon('edit'), el('span', { class: 'sr-only', text: t('followFill', q) })),
    ))),
  );
}

function sendFromComposer(q) {
  if (isBusy()) {
    if (!isAsking()) announce(t('cmpHintLoading'));
    return false;
  }
  if (!snapshot || snapshot.kind !== 'thread') {
    go({ view: 'ask', q, ...currentFilters() });
    return true;
  }
  askFollowup(q);
  return true;
}

function askFollowup(q) {
  if (!snapshot || snapshot.kind !== 'thread' || isBusy()) return;
  const fromComposer = document.activeElement === composer.textarea;
  const prev = snapshot.turns[snapshot.turns.length - 1];
  const turn = newTurn(q.slice(0, 500), snapshot.personaId ? NO_FILTERS : currentFilters());
  snapshot.turns.push(turn);
  // Drop a dead placeholder (a shared link that never loaded) instead of keeping it above.
  if (prev && (prev.phase === 'missing' || (prev.phase === 'error' && prev.reload))) {
    snapshot.turns.splice(snapshot.turns.indexOf(prev), 1);
    const pr = refs.get(prev.id);
    if (pr) pr.root.remove();
  }
  chat.log.append(turnShell(turn));
  if (prev && refs.has(prev.id)) paintTurn(prev); // its follow-ups, edit and regenerate go away
  paintComposerLabel();
  if (chat.empty) paintEmpty();
  document.title = `${q} · ${t('brand')}`;
  pinned = true;
  askTurn(turn);
  jumpToLatest({ focus: false });
  if (!fromComposer) focusAfterSend(turn);
}

// --- following the newest content ---------------------------------------------
function chatGap() {
  if (!chat || !document.contains(chat.wrap)) return 0;
  return chat.wrap.getBoundingClientRect().bottom - window.innerHeight;
}
function followLatest() {
  if (!pinned || !isChatView()) return;
  const gap = chatGap();
  if (gap > 1) window.scrollBy({ top: gap, behavior: 'auto' });
}
function updateJump() {
  if (!chat) return;
  chat.jump.hidden = !isChatView() || chatGap() <= 160;
}
function jumpToLatest({ focus = true } = {}) {
  pinned = true;
  const gap = chatGap();
  if (gap > 0) window.scrollBy({ top: gap, behavior: focus ? scrollBehavior() : 'auto' });
  if (focus && snapshot && snapshot.turns.length) {
    const r = refs.get(snapshot.turns[snapshot.turns.length - 1].id);
    if (r) r.bot.focus({ preventScroll: true });
  }
  updateJump();
}
let scrollFrame = 0;
window.addEventListener('scroll', () => {
  if (!isChatView() || scrollFrame) return;
  scrollFrame = requestAnimationFrame(() => {
    scrollFrame = 0;
    pinned = chatGap() <= 120;
    updateJump();
  });
}, { passive: true });

// Mobile: keep the docked composer above the on-screen keyboard (iOS does not
// resize the layout viewport; Chrome does, via interactive-widget in the meta).
if (window.visualViewport) {
  const vv = window.visualViewport;
  const fit = () => {
    const kb = Math.max(0, window.innerHeight - vv.height - vv.offsetTop);
    document.documentElement.style.setProperty('--kb', `${Math.round(kb)}px`); // CSSOM
  };
  vv.addEventListener('resize', fit);
  vv.addEventListener('scroll', fit);
}

// ---------------------------------------------------------------------------
// SEARCH: numbered pages of moments (flat) or of videos (grouped).
// ---------------------------------------------------------------------------
const PAGE_K = 10;
const maxOffset = (grouped) => (SEARCH_V3 === false ? 50 : grouped ? 90 : 190);

async function runSearch(r) {
  const s = {
    kind: 'search', q: r.q, f: { ch: r.ch, from: r.from, to: r.to, sort: r.sort }, page: r.p,
    grouped: F.group, groups: [], results: [], total: null, capped: false, pages: null, hasNext: false,
    phase: 'loading', error: null, extra: {}, heat: null,
  };
  snapshot = s;
  document.title = `${r.q} · ${t('brand')}`;
  renderSearch();
  const offset = (r.p - 1) * PAGE_K;
  if (offset > maxOffset(s.grouped)) { s.phase = 'badpage'; renderSearch(); return; }
  announce(t('findingSources'));
  const ctrl = newController();
  try {
    const body = await backend.search({
      q: s.q, k: PAGE_K, offset: F.v2 ? offset : 0, channel: s.f.ch,
      from: F.filters ? s.f.from : '', to: F.filters ? s.f.to : '', sort: F.filters ? s.f.sort : '', group: s.grouped ? 'video' : '',
    }, ctrl.signal);
    if (snapshot !== s) return;
    const v3 = typeof body.total === 'number' && Object.prototype.hasOwnProperty.call(body, 'next_offset');
    if (F.v2) SEARCH_V3 = v3;
    if (s.grouped && Array.isArray(body.groups)) {
      s.groups = body.groups.map((g) => {
        const video = sanitizeVideo(g && g.video);
        if (!video) return null;
        return { video, moments: sanitizeSources(g.moments).map((m) => ({ ...m, duration: m.duration || video.duration })) };
      }).filter(Boolean);
    } else {
      s.grouped = false;
      s.results = (Array.isArray(body.results) ? body.results : []).map((x, i) => sanitizeSource(x, offset + i + 1)).filter(Boolean);
    }
    const count = s.grouped ? s.groups.length : s.results.length;
    if (v3) {
      s.total = Math.max(0, Math.floor(body.total));
      s.capped = body.total_capped === true;
      s.hasNext = Number.isInteger(body.next_offset);
      s.pages = Math.max(1, Math.min(Math.ceil(s.total / PAGE_K), Math.floor(maxOffset(s.grouped) / PAGE_K) + 1));
    } else {
      // v2: no total. Prev / next from has_more, never past offset 50.
      s.hasNext = F.v2 && body.has_more === true && offset + PAGE_K <= maxOffset(s.grouped);
    }
    s.phase = count ? 'done' : r.p > 1 ? 'badpage' : 'empty';
    renderSearch();
    if (count && s.grouped && F.heat) loadSearchHeat(s);
    if (!count) announce(r.p > 1 ? t('pageMissing') : t('emptyTitle'));
    else if (s.grouped) announce(t('srGroups', s.groups.length, s.groups.reduce((a, g) => a + g.moments.length, 0)));
    else announce(t('srResults', s.results.length));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (snapshot !== s) return;
    const e = err instanceof ApiError ? err : new ApiError('network');
    if (e.kind === 'bad_request' && r.p > 1) {
      s.phase = 'badpage';
    } else {
      s.phase = 'error';
      s.error = e;
    }
    renderSearch();
    announce(noticeText(e)[0]);
  } finally {
    controllers.delete(ctrl);
  }
}

// Scene heatmap: one request for the page's videos, painted into the timelines already
// on screen (and into any re-rendered item later). Best effort: errors only skip it.
async function loadSearchHeat(s) {
  const ids = s.groups.map((g) => g.video.video_id).filter((v) => YT_ID.test(v) || MOCK).slice(0, 12);
  if (!ids.length || !backend.vizHeat) return;
  const ctrl = newController();
  try {
    const body = await backend.vizHeat(s.q, ids, ctrl.signal);
    if (snapshot !== s) return;
    s.heat = sanitizeHeat(body);
    for (const g of s.groups) {
      const h = s.heat[g.video.video_id];
      const li = content.querySelector(`.vg[data-video="${g.video.video_id}"]`);
      if (h && li) paintHeat(li.querySelector('.tl'), g.video, h);
    }
    const list = content.querySelector('.results .vgroups');
    if (list && Object.keys(s.heat).length && !content.querySelector('.results .heat-legend')) list.before(heatLegend());
  } catch (err) {
    if (err && err.name === 'AbortError') return;
  } finally {
    controllers.delete(ctrl);
  }
}

function searchTitle(s) {
  if (s.phase === 'loading') return t('findingSources');
  if (s.phase !== 'done') return t('resultsTitle', 0);
  if (s.total !== null) {
    if (s.grouped) return s.capped ? t('groupsCapped', formatNumber(s.total)) : t('groupsTotal', formatNumber(s.total));
    return s.capped ? t('resultsCapped', formatNumber(s.total)) : t('resultsTotal', formatNumber(s.total));
  }
  return s.grouped ? t('groupsTitle', s.groups.length) : t('resultsTitle', s.results.length);
}

function renderSearch() {
  const s = snapshot;
  const wrap = el('section', { class: 'results', 'aria-labelledby': 'results-h', 'aria-busy': s.phase === 'loading' ? 'true' : 'false' });
  const sub = [el('span', { class: 'results-query', text: `“${s.q}”` }), ...filterChips(s.f)];
  if (s.phase === 'done' && (s.pages > 1 || s.page > 1)) sub.push(el('span', { class: 'tnum', text: s.pages ? t('pageSuffix', s.page, s.pages) : t('pageOnly', s.page) }));
  wrap.append(el('header', { class: 'results-head' },
    el('h2', { id: 'results-h', class: 'results-title', text: searchTitle(s) }),
    el('p', { class: 'results-q' }, ...joinWithDots(sub)),
  ));
  if (s.phase === 'loading') {
    wrap.append(el('ol', { class: 'vgroups', 'aria-hidden': 'true' }, ...Array.from({ length: 3 }, () => el('li', { class: 'vg is-ghost' }, el('span', { class: 'vg-thumb' }, el('span', { class: 'thumb' })), el('span', { class: 'vg-head' }, el('span', { class: 'ghost-line' }), el('span', { class: 'ghost-line short' })), el('span', { class: 'vg-body' }, el('span', { class: 'ghost-line' }))))));
  } else if (s.phase === 'error') {
    wrap.append(notice(s.error, { onRetry: () => runSearch(route) }));
  } else if (s.phase === 'empty') {
    wrap.append(notice(null));
  } else if (s.phase === 'badpage') {
    wrap.append(el('div', { class: 'notice notice-empty' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '?' }),
      el('div', { class: 'notice-text' }, el('p', { class: 'notice-title', text: t('pageMissing') }), el('p', { class: 'notice-body', text: t('pageMissingBody') })),
      el('a', { class: 'btn btn-line', href: buildUrl({ ...route, p: 1 }), 'data-nav': true }, el('span', { text: t('pageFirst') })),
    ));
  } else {
    const list = el('ol', { class: s.grouped ? 'vgroups' : 'vgroups is-flat', role: 'list', start: s.grouped ? null : String((s.page - 1) * PAGE_K + 1) });
    if (s.grouped) s.groups.forEach((g) => list.append(groupItem(g)));
    else s.results.forEach((m) => list.append(hitItem(m)));
    if (s.heat && Object.keys(s.heat).length) wrap.append(heatLegend());
    wrap.append(list);
    const nav = pager({ page: s.page, pages: s.pages, hasNext: s.hasNext, href: (n) => buildUrl({ ...route, view: 'search', p: n }), label: t('pagerSearch') });
    if (nav) wrap.append(nav);
  }
  // A re-render (loading → results) must not drop focus from the heading.
  const keepFocus = document.activeElement && document.activeElement.id === 'results-h';
  content.replaceChildren(wrap);
  if (keepFocus) { const h = $('#results-h'); h.setAttribute('tabindex', '-1'); h.focus({ preventScroll: true }); }
  defineSearchQueue();
  if (!player.isPlaying()) player.cue('search');
}

function defineSearchQueue() {
  const s = snapshot;
  const items = s.grouped ? s.groups.flatMap((g) => g.moments) : s.results;
  player.defineQueue('search', items);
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
  if (tl && s.heat && s.heat[v.video_id]) paintHeat(tl, v, s.heat[v.video_id]);
  body.append(el('ol', { class: 'vg-moments', role: 'list' }, ...g.moments.map((m) => el('li', {}, momentButton(m, 'search', tid)))));
  const extra = s.extra[v.video_id] || {};
  const actions = el('div', { class: 'vg-actions' });
  if (F.moments) {
    const busy = extra.phase === 'loading' || extra.phase === 'none';
    actions.append(el('button', { type: 'button', class: 'btn btn-quiet btn-sm btn-more-in', 'aria-disabled': busy ? 'true' : null, onclick: () => { if (!busy) moreInVideo(g, li); } },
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
      el('h3', { class: 'vg-title', id: tid, lang: lg }, F.v2 ? el('a', { href: videoHref(m.video_id, { t: m.start, vq: snapshot.q }), 'data-nav': true, text: m.title }) : el('span', { class: 'hit-title', text: m.title })),
      el('p', { class: 'vg-meta' }, metaLine(lineBadge(m.channel), formatDate(m.upload_date))),
    ),
    el('div', { class: 'vg-body' },
      el('ol', { class: 'vg-moments', role: 'list' }, el('li', {}, momentButton(m, 'search', tid))),
      out ? el('div', { class: 'vg-actions' }, el('a', { class: 'text-link', href: watchUrl(m.video_id, m.start), target: '_blank', rel: 'noopener noreferrer', 'aria-label': t('openYTAria', m.title) }, el('span', { text: t('openYT') }), icon('out'))) : null,
    ),
  );
}

// ---------------------------------------------------------------------------
// LIBRARY: every video, filterable by channel / period / title, paged.
// The shell (heading + filters) is built once, so focus stays on a filter
// while its results change; only the results region is replaced.
// ---------------------------------------------------------------------------
const LIB_K = 24;
let lib = null;

function viewLibrary(r, cached, { keepShell }) {
  document.title = `${t('libTitle')} · ${t('brand')}`;
  if (!keepShell || !lib || lib.lang !== lang()) buildLibraryShell();
  syncLibrary(r);
  if (cached) { snapshot = cached; paintLibrary(); return; }
  loadLibrary(r);
}

function buildLibraryShell() {
  const field = el('input', { id: 'lq', type: 'search', maxlength: '100', autocomplete: 'off', class: 'lib-input', placeholder: t('libSearchPlaceholder') });
  const chs = [['all', t('chAll')], ['ko', t('chKo')], ['en', t('chEn')]];
  const seg = el('fieldset', { class: 'chips chips-seg' },
    el('legend', { class: 'sr-only', text: t('channelLegend') }),
    ...chs.map(([v, label]) => el('label', { class: `chip-radio${v !== 'all' ? ` ch-${v}` : ''}` },
      el('input', { type: 'radio', name: 'lib-ch', value: v }),
      el('span', {}, v !== 'all' ? el('span', { class: 'line-dot', 'aria-hidden': 'true' }) : null, el('span', { text: label })))),
  );
  const years = yearList();
  const mkSel = (id, anyKey) => el('select', { id, class: 'select' }, el('option', { value: '', text: t(anyKey) }), ...years.map((y) => el('option', { value: y, text: y })));
  const from = mkSel('lib-from', 'periodAnyFrom');
  const to = mkSel('lib-to', 'periodAnyTo');
  const sort = el('select', { id: 'lib-sort', class: 'select' }, el('option', { value: 'newest', text: t('sortNewest') }), el('option', { value: 'oldest', text: t('sortOldest') }));
  const count = el('p', { class: 'section-aside tnum', id: 'lib-count' });
  const results = el('div', { class: 'lib-results', 'aria-labelledby': 'lib-h' });
  const searchForm = el('form', { class: 'lib-search', role: 'search', novalidate: true, 'aria-label': t('libSearchLabel') },
    el('label', { class: 'sr-only', for: 'lq', text: t('libSearchLabel') }),
    icon('search', 'lib-search-icon'),
    field,
    el('button', { type: 'submit', class: 'pill pill-quiet' }, el('span', { text: t('libSearchSubmit') })),
  );
  const tools = el('div', { class: 'lib-tools', role: 'group', 'aria-label': t('libFilters') },
    seg,
    el('span', { class: 'lib-period' },
      el('label', { class: 'sr-only', for: 'lib-from', text: t('periodFrom') }), from,
      el('span', { class: 'period-dash', 'aria-hidden': 'true', text: '–' }),
      el('label', { class: 'sr-only', for: 'lib-to', text: t('periodTo') }), to),
    el('span', { class: 'lib-sort' }, el('label', { for: 'lib-sort', class: 'lib-label', text: t('sortLabel') }), sort),
  );
  const wrap = el('section', { class: 'library', 'aria-labelledby': 'lib-h' },
    el('div', { class: 'section-head' }, el('h2', { id: 'lib-h', class: 'results-title', text: t('libTitle') }), count),
    searchForm, tools, results);
  const nav = (patch) => go({ ...route, view: 'library', ...patch, p: 1 }, { focus: 'none' });
  searchForm.addEventListener('submit', (e) => { e.preventDefault(); nav({ lq: field.value.trim().slice(0, 100) }); });
  seg.addEventListener('change', (e) => nav({ ch: e.target.value }));
  from.addEventListener('change', () => { if (to.value && from.value > to.value) to.value = from.value; nav({ from: from.value, to: to.value }); });
  to.addEventListener('change', () => { if (from.value && to.value && to.value < from.value) from.value = to.value; nav({ from: from.value, to: to.value }); });
  sort.addEventListener('change', () => nav({ sort: sort.value }));
  lib = { wrap, field, seg, from, to, sort, count, results, lang: lang() };
  content.replaceChildren(wrap);
}

function syncLibrary(r) {
  if (document.activeElement !== lib.field) lib.field.value = r.lq;
  for (const i of lib.seg.querySelectorAll('input')) i.checked = i.value === r.ch;
  lib.from.value = r.from;
  lib.to.value = r.to;
  lib.sort.value = r.sort === 'oldest' ? 'oldest' : 'newest';
}

async function loadLibrary(r) {
  const s = { kind: 'library', r, items: [], total: 0, pages: 0, hasNext: false, phase: 'loading', error: null };
  snapshot = s;
  paintLibrary();
  const ctrl = newController();
  try {
    const body = await backend.videos({ channel: r.ch, from: r.from, to: r.to, q: r.lq, sort: r.sort === 'oldest' ? 'oldest' : 'newest', limit: LIB_K, offset: (r.p - 1) * LIB_K }, ctrl.signal);
    if (snapshot !== s) return;
    s.items = (Array.isArray(body && body.items) ? body.items : []).map(sanitizeVideo).filter(Boolean);
    s.total = Math.max(0, Math.floor(Number(body && body.total) || 0));
    s.pages = s.total ? Math.min(LIB_MAX_PAGE, Math.ceil(s.total / LIB_K)) : 0;
    s.hasNext = Number.isInteger(body && body.next_offset) || (r.p * LIB_K < s.total);
    s.phase = s.items.length ? 'done' : r.p > 1 ? 'badpage' : 'empty';
    paintLibrary();
    announce(s.items.length ? lib.count.textContent : t('libEmpty'));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (snapshot !== s) return;
    s.phase = 'error';
    s.error = err instanceof ApiError ? err : new ApiError('network');
    paintLibrary();
  } finally {
    controllers.delete(ctrl);
  }
}

function paintLibrary() {
  const s = snapshot;
  if (!lib || !s) return;
  const r = s.r;
  lib.results.setAttribute('aria-busy', s.phase === 'loading' ? 'true' : 'false');
  lib.count.textContent = s.phase === 'done' ? (r.lq ? t('libCountQ', r.lq, formatNumber(s.total)) : t('libCount', formatNumber(s.total))) + (s.pages > 1 ? ` · ${t('pageSuffix', r.p, s.pages)}` : '') : '';
  const out = [];
  if (s.phase === 'loading') out.push(el('ul', { class: 'vgrid', role: 'list' }, ...ghostCards(8)));
  else if (s.phase === 'error') out.push(notice(s.error, { onRetry: () => loadLibrary(r) }));
  else if (s.phase === 'empty' || s.phase === 'badpage') {
    out.push(el('div', { class: 'notice notice-empty' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '0' }),
      el('div', { class: 'notice-text' },
        el('p', { class: 'notice-title', text: s.phase === 'badpage' ? t('pageMissing') : t('libEmpty') }),
        el('p', { class: 'notice-body', text: s.phase === 'badpage' ? t('pageMissingBody') : t('libEmptyBody') })),
      el('a', { class: 'btn btn-line', href: s.phase === 'badpage' ? libraryHref({ ...r, p: 1 }) : libraryHref({}), 'data-nav': true }, el('span', { text: s.phase === 'badpage' ? t('pageFirst') : t('libReset') })),
    ));
  } else {
    out.push(el('ul', { class: 'vgrid', role: 'list' }, ...s.items.map(videoCard)));
    const nav = pager({ page: r.p, pages: s.pages, hasNext: s.hasNext, href: (n) => libraryHref({ ...r, p: n }), label: t('pagerLibrary') });
    if (nav) out.push(nav);
  }
  lib.results.replaceChildren(...out);
}

// ---------------------------------------------------------------------------
// CEO와 대화: the gallery of people (?ceo=). Like the library, the shell is
// built once so focus stays on a filter while only the results change.
// ---------------------------------------------------------------------------
const CEO_K = 24;
let gal = null;

function viewCeos(r, cached, { keepShell }) {
  document.title = `${t('ceoTitle')} · ${t('brand')}`;
  if (!keepShell || !gal || gal.lang !== lang()) buildCeoShell();
  syncCeos(r);
  if (cached) { snapshot = cached; paintCeos(); return; }
  loadCeos(r);
}

function buildCeoShell() {
  const field = el('input', { id: 'cq', type: 'search', maxlength: '100', autocomplete: 'off', class: 'lib-input', placeholder: t('ceoSearchPlaceholder') });
  // Role and channel are one choice each: radios styled as chips (arrow keys move and select).
  const radios = (name, legend, opts) => el('fieldset', { class: 'chips chips-seg' },
    el('legend', { class: 'sr-only', text: legend }),
    ...opts.map(([v, label, cls]) => el('label', { class: `chip-radio${cls ? ` ${cls}` : ''}` },
      el('input', { type: 'radio', name, value: v }),
      el('span', {}, cls ? el('span', { class: 'line-dot', 'aria-hidden': 'true' }) : null, el('span', { text: label })))));
  const kind = radios('ceo-kind', t('kindLegend'), [['all', t('kindAll')], ['founder', t('kindFounder')], ['ceo', t('kindCeo')], ['investor', t('kindInvestor')]]);
  const ch = radios('ceo-ch', t('channelLegend'), [['all', t('chAll')], ['ko', t('chKo'), 'ch-ko'], ['en', t('chEn'), 'ch-en']]);
  const sort = el('select', { id: 'ceo-sort', class: 'select' },
    ...[['featured', 'ceoSortFeatured'], ['videos', 'ceoSortVideos'], ['name', 'ceoSortName'], ['recent', 'ceoSortRecent']].map(([v, k]) => el('option', { value: v, text: t(k) })));
  const count = el('p', { class: 'section-aside tnum', id: 'ceo-count' });
  const results = el('div', { class: 'ceo-results', 'aria-labelledby': 'ceo-h' });
  const searchForm = el('form', { class: 'lib-search', role: 'search', novalidate: true, 'aria-label': t('ceoSearchLabel') },
    el('label', { class: 'sr-only', for: 'cq', text: t('ceoSearchLabel') }),
    icon('search', 'lib-search-icon'),
    field,
    el('button', { type: 'submit', class: 'pill pill-quiet' }, el('span', { text: t('ceoSearchSubmit') })),
  );
  const tools = el('div', { class: 'lib-tools', role: 'group', 'aria-label': t('ceoFilters') },
    kind, ch,
    el('span', { class: 'lib-sort' }, el('label', { for: 'ceo-sort', class: 'lib-label', text: t('sortLabel') }), sort),
  );
  const wrap = el('section', { class: 'ceos', 'aria-labelledby': 'ceo-h' },
    el('div', { class: 'ceos-head' },
      el('h2', { id: 'ceo-h', class: 'results-title', text: t('ceoTitle') }),
      el('p', { class: 'ceos-lede', text: t('ceoLede') }),
      el('p', { class: 'p-note is-gallery' }, icon('info'), el('span', { text: t('ceoNoteAll') }))),
    searchForm, tools, count, results);
  const nav = (patch) => go({ ...route, view: 'ceos', ...patch, p: 1 }, { focus: 'none' });
  searchForm.addEventListener('submit', (e) => { e.preventDefault(); nav({ cq: field.value.trim().slice(0, 100) }); });
  kind.addEventListener('change', (e) => nav({ kind: e.target.value }));
  ch.addEventListener('change', (e) => nav({ cch: e.target.value }));
  sort.addEventListener('change', () => nav({ csort: sort.value }));
  gal = { wrap, field, kind, ch, sort, count, results, lang: lang() };
  content.replaceChildren(wrap);
}

function syncCeos(r) {
  if (document.activeElement !== gal.field) gal.field.value = r.cq;
  for (const i of gal.kind.querySelectorAll('input')) i.checked = i.value === r.kind;
  for (const i of gal.ch.querySelectorAll('input')) i.checked = i.value === r.cch;
  gal.sort.value = r.csort;
}

const ceoFiltered = (r) => !!(r.cq || r.kind !== 'all' || r.cch !== 'all');

async function loadCeos(r) {
  const s = { kind: 'ceos', r, items: [], total: 0, pages: 0, hasNext: false, phase: 'loading', error: null };
  snapshot = s;
  paintCeos();
  const ctrl = newController();
  try {
    const body = await backend.personas({ q: r.cq, kind: r.kind, channel: r.cch, sort: r.csort, limit: CEO_K, offset: (r.p - 1) * CEO_K }, ctrl.signal);
    if (snapshot !== s) return;
    s.items = (Array.isArray(body && body.personas) ? body.personas : []).map(sanitizeCard).filter(Boolean);
    s.total = Math.max(0, Math.floor(Number(body && body.total) || 0)) || s.items.length;
    s.pages = s.total ? Math.min(CEO_MAX_PAGE, Math.ceil(s.total / CEO_K)) : 0;
    s.hasNext = Number.isInteger(body && body.next_offset) || r.p * CEO_K < s.total;
    s.phase = s.items.length ? 'done' : r.p > 1 ? 'badpage' : ceoFiltered(r) ? 'empty' : 'none';
    paintCeos();
    announce(s.items.length ? gal.count.textContent : t(s.phase === 'none' ? 'ceoNone' : 'ceoEmpty'));
  } catch (err) {
    if (err && err.name === 'AbortError') return;
    if (snapshot !== s) return;
    // No persona data on this server: the same as an empty list.
    if (err instanceof ApiError && err.kind === 'not_found') s.phase = 'none';
    else { s.phase = 'error'; s.error = err instanceof ApiError ? err : new ApiError('network'); }
    paintCeos();
  } finally {
    controllers.delete(ctrl);
  }
}

function paintCeos() {
  const s = snapshot;
  if (!gal || !s) return;
  const r = s.r;
  gal.results.setAttribute('aria-busy', s.phase === 'loading' ? 'true' : 'false');
  gal.count.textContent = s.phase === 'done'
    ? (r.cq ? t('ceoCountQ', r.cq, formatNumber(s.total)) : t('ceoCount', formatNumber(s.total))) + (s.pages > 1 ? ` · ${t('pageSuffix', r.p, s.pages)}` : '')
    : '';
  gal.count.hidden = s.phase !== 'done';
  const out = [];
  if (s.phase === 'loading') out.push(el('ul', { class: 'pgrid', role: 'list' }, ...ghostPersonaCards(8)));
  else if (s.phase === 'error') out.push(notice(s.error, { onRetry: () => loadCeos(r) }));
  else if (s.phase === 'empty' || s.phase === 'badpage' || s.phase === 'none') {
    const [title, body] = s.phase === 'badpage' ? [t('pageMissing'), t('pageMissingBody')] : s.phase === 'none' ? [t('ceoNone'), t('ceoNoneBody')] : [t('ceoEmpty'), t('ceoEmptyBody')];
    out.push(el('div', { class: 'notice notice-empty' },
      el('span', { class: 'notice-sign', 'aria-hidden': 'true', text: '0' }),
      el('div', { class: 'notice-text' }, el('p', { class: 'notice-title', text: title }), el('p', { class: 'notice-body', text: body })),
      s.phase === 'none' ? null : el('a', { class: 'btn btn-line', href: s.phase === 'badpage' ? ceosHref({ ...r, p: 1 }) : ceosHref(), 'data-nav': true },
        el('span', { text: s.phase === 'badpage' ? t('pageFirst') : t('ceoReset') })),
    ));
  } else {
    out.push(el('ul', { class: 'pgrid', role: 'list' }, ...s.items.map((p) => personaCard(p, personaHref(p.id)))));
    const nav = pager({ page: r.p, pages: s.pages, hasNext: s.hasNext, href: (n) => ceosHref({ ...r, p: n }), label: t('pagerCeo') });
    if (nav) out.push(nav);
  }
  gal.results.replaceChildren(...out);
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
  document.title = `${s.video ? s.video.title : v.title} · ${t('brand')}`;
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
      const field = el('input', { id: 'vq', type: 'search', maxlength: '500', autocomplete: 'off', class: 'lib-input', placeholder: t('videoFindPlaceholder') });
      field.value = s.q || '';
      const f = el('form', { class: 'lib-search in-video', role: 'search', novalidate: true, 'aria-labelledby': 'vfind-h' },
        el('label', { class: 'sr-only', for: 'vq', text: t('videoFindLabel') }),
        icon('search', 'lib-search-icon'),
        field,
        el('button', { type: 'submit', class: 'pill pill-quiet' }, el('span', { text: t('videoFindSubmit') })),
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
    if (tl && s.heat && s.heat.q === s.q && s.heat.data) { paintHeat(tl, v, s.heat.data); found.push(heatLegend()); }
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
    if (s.moments.length && F.heat && backend.vizHeat) {
      try {
        const hb = await backend.vizHeat(q, [s.id], ctrl.signal);
        if (snapshot !== s || s.q !== q) return;
        const data = sanitizeHeat(hb)[s.id];
        if (data) { s.heat = { q, data }; paintVideo(); }
      } catch (err) { if (err && err.name === 'AbortError') return; }
    }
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
  const x = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), window.innerWidth - w - 8);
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
function setBusyUi() {
  const busy = isAsking() && isChatView();
  const loading = !busy && isBusy() && isChatView();
  composer.setBusy(busy);
  composer.setHint(busy ? t('cmpHintBusy') : loading ? t('cmpHintLoading') : t('cmpHint'));
  form.setAttribute('aria-busy', 'false');
}

form.addEventListener('submit', (e) => {
  e.preventDefault();
  const q = input.value.trim().slice(0, 500);
  if (!q) { input.focus(); return; }
  sg.close();
  const f = currentFilters();
  if (currentMode() === 'search') go({ view: 'search', q, ...f, p: 1 }, { focus: 'none' });
  else go({ view: 'ask', q, ...f });
});

form.addEventListener('change', (e) => {
  const tgt = e.target;
  if (tgt === input) return;
  if (tgt.name === 'mode') {
    reflectMode();
    if (route.view === 'search' && input.value.trim()) go({ view: 'ask', q: input.value.trim().slice(0, 500), ...currentFilters() });
    return;
  }
  if (tgt === selFrom && selTo.value && selFrom.value > selTo.value) selTo.value = selFrom.value;
  if (tgt === selTo && selFrom.value && selTo.value && selTo.value < selFrom.value) selFrom.value = selTo.value;
  const f = currentFilters();
  if (route.view === 'search') go({ view: 'search', q: route.q, ...f, p: 1 });
  else if (isChatView()) { paintComposerChips(); toast(t('filtersNextTurn')); }
  else if (route.view === 'home') { route = { ...route, ...f }; history.replaceState(null, '', buildUrl({ view: 'home' })); currentKey = location.search; viewHome(); }
});

function exampleList() {
  if (CATALOG && CATALOG.examples.length) return CATALOG.examples.map(pick).filter(Boolean).slice(0, 6);
  return t('examples');
}

function renderExamples() {
  const list = $('#examples-list');
  list.replaceChildren(...exampleList().map((q) => el('li', {},
    el('button', { type: 'button', class: 'example', onclick: () => {
      if (isBusy()) return;
      const mode = form.querySelector('input[name="mode"][value="ask"]');
      mode.checked = true;
      reflectMode();
      go({ view: 'ask', q, ...currentFilters() });
    } }, el('span', { text: q }), icon('arrow')),
  )));
}

function yearList() {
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
  return years;
}

function populateYears() {
  const years = yearList();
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
  const dialogOpen = !!document.querySelector('dialog[open]');
  if (e.key === 'Escape') {
    if (dialogOpen) return; // the dialog closes itself (and keeps the player playing)
    if (!peek.hidden) { hidePeek(); return; }
    if (!typing && player.isPlaying()) { player.closePlayer(); return; }
    return;
  }
  if (typing || dialogOpen || !singleKeys) return;
  if (e.key === '/') {
    e.preventDefault();
    if (isChatView() && chat && document.contains(composer.textarea)) composer.focus();
    else { input.focus(); input.select(); }
  } else if (e.key === '?') { e.preventDefault(); openKeys(); }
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
  else if (snapshot && snapshot.kind === 'ceos') { buildCeoShell(); syncCeos(snapshot.r); paintCeos(); }
  else if (snapshot && snapshot.kind === 'thread') renderThread();
  else if (snapshot && snapshot.kind === 'search') renderSearch();
  else if (snapshot && snapshot.kind === 'library') { buildLibraryShell(); syncLibrary(snapshot.r); paintLibrary(); }
  else if (snapshot && snapshot.kind === 'video') paintVideo();
  else if (route.view === 'viz') { if (route.viz === 'compare') compare.relabel(route); else if (PVIZ.includes(route.viz)) peopleViz.relabel(route); else insights.relabel(route); }
  player.relabel();
}

/** The header's "CEO와 대화" link: shown when the server has personas, current on their pages. */
function paintNav() {
  if (!navCeo) return;
  navCeo.closest('nav').hidden = !F.personas && !F.viz;
  navCeo.hidden = !F.personas;
  navCeo.href = ceosHref();
  const here = route.view === 'ceos' || route.view === 'persona';
  if (here) navCeo.setAttribute('aria-current', 'page');
  else navCeo.removeAttribute('aria-current');
  if (navViz) {
    navViz.hidden = !F.viz;
    if (route.view === 'viz') navViz.setAttribute('aria-current', 'page');
    else navViz.removeAttribute('aria-current');
  }
}

function applyLanguage() {
  applyStatic();
  paintNav();
  for (const b of $$('.lang-btn')) b.setAttribute('aria-pressed', String(b.dataset.lang === lang()));
  composer.relabel();
  renderExamples();
  populateYears();
  reflectMode();
  setBusyUi();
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
      // v4: "CEO와 대화" when the server has persona data.
      personas: !!(meta.personas && typeof meta.personas === 'object' && Number(meta.personas.count) > 0),
      // v5: keyword trends and the people map.
      viz: !!(meta.viz && typeof meta.viz === 'object' && meta.viz.trends === true),
      heat: !!(meta.viz && typeof meta.viz === 'object' && meta.viz.heat === true),
    });
    setVizViews(meta.viz && typeof meta.viz === 'object' ? meta.viz : null);
    result = 'v2';
  } catch (err) {
    // v1 server (or meta unavailable): keep every v2 feature off for now.
    if (err instanceof ApiError && err.kind === 'not_found') result = 'v1';
  } finally {
    clearTimeout(timer);
  }
  document.body.classList.toggle('has-v2', F.v2);
  paintNav();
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
  if (MOCK) banner.querySelector('p').dataset.i18n = MOCK_VERSION === 1 ? 'mockBannerV1' : MOCK_VERSION === 2 ? 'mockBannerV2' : 'mockBanner';
  document.body.classList.toggle('is-mock', MOCK);
  player.initPlayer($('#rail'), { mock: MOCK });
  applyLanguage();
  document.body.dataset.view = route.view;
  const catalog = loadCatalog(CATALOG_PATH).then((c) => { CATALOG = c; });
  const features = await detectFeatures();
  await Promise.race([catalog, new Promise((res) => { setTimeout(res, 1200); })]);
  if (features === 'unknown') retryFeatures();
  populateYears();
  renderExamples();
  // If a question was already sent while the catalog/meta were loading, that
  // view is live: don't re-run it.
  if (!navigatedEarly) {
    history.replaceState(null, '', location.search ? location.search : location.pathname);
    currentKey = location.search;
    show(readRoute());
  }
  renderFooterStats();
  // A slow catalog: fill the home page in when it arrives.
  catalog.then(() => { renderExamples(); if (route.view === 'home' && CATALOG && !$('.explore')) viewHome(); });
  if (!META) {
    backend.health().then((h) => { HEALTH = h; renderFooterStats(); if (route.view === 'home') viewHome(); }).catch(() => {});
  }
}

boot();
