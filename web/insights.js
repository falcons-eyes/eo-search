// v5 visual views: "키워드 흐름" (a streamgraph of keyword mentions per half-year) and
// "창업자 지도" (people placed by what they said, grouped into islands).
// Both draw plain SVG; no chart library. Colors come from --s1..--s8 in styles.css
// (validated on the dark ground: adjacent CVD ΔE >= 10, every slot >= 3:1).
import { el, icon, announce, clock, momentKey, sanitizeSource, thumb, langOf, dateText, scrollBehavior } from './dom.js';
import { t, lang, formatNumber } from './i18n.js';
import { ApiError } from './api.js';
import * as player from './player.js';
import { PID_RE, KINDS, pk, initials } from './personas.js';

const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}, ...kids) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined && v !== false) n.setAttribute(k, String(v));
  for (const c of kids.flat()) if (c) n.append(c);
  return n;
};
const MAX_SEL = 8;
const TERM_RE = /^[a-z]{2,16}$/;
const PERIOD_RE = /^(\d{4})-H([12])$/;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const pct = (v) => (v >= 0.1 ? Math.round(v * 100) : Math.round(v * 1000) / 10);

export function periodLabel(id, { short = false } = {}) {
  const m = PERIOD_RE.exec(id || '');
  if (!m) return '';
  return t(short ? (m[2] === '1' ? 'vizH1Short' : 'vizH2Short') : (m[2] === '1' ? 'vizH1' : 'vizH2'), m[1]);
}

/** Parse ?kw= into at most MAX_SEL known-looking ids (the server's list decides the rest). */
export const parseTerms = (s) => [...new Set(String(s || '').split(',').map((x) => x.trim()).filter((x) => TERM_RE.test(x)))].slice(0, MAX_SEL);

const ALL_VIEWS = [['trends', 'vizTrends', 'trendsLede'], ['map', 'vizMap', 'mapLede'], ['compare', 'vizCompare', 'compareLede'],
  ['debates', 'vizDebates', 'debatesLede'], ['journeys', 'vizJourneys', 'journeysLede'], ['network', 'vizNetwork', 'networkLede']];
let VIEWS = ALL_VIEWS.slice(0, 3);
/** Which visual views this server offers (from /api/meta viz flags). */
export function setVizViews(flags) {
  VIEWS = ALL_VIEWS.filter(([v]) => ['trends', 'map', 'compare'].includes(v) || (flags && flags[v] === true));
}

/** The shared head of the visual views: tabs, title, lede. */
export function vizHead(which) {
  const cur = ALL_VIEWS.find((x) => x[0] === which) || ALL_VIEWS[0];
  const tabs = el('nav', { class: 'viz-tabs', 'aria-label': t('vizTabsLabel') },
    ...VIEWS.map(([v, key]) =>
      el('a', { class: 'viz-tab', href: `?viz=${v}`, 'data-nav': true, 'aria-current': v === which ? 'page' : null }, el('span', { text: t(key) }))));
  return el('div', { class: 'viz-head' },
    tabs,
    el('h2', { class: 'results-title', id: 'viz-h', text: t(cur[1]) }),
    el('p', { class: 'ceos-lede', text: t(cur[2]) }));
}

/**
 * deps: { backend, content, newController, releaseController, notice, momentButton,
 *         setUrl(patch), personaHref(id) }
 */
export function createInsights(deps) {
  const { backend, content } = deps;
  const trendsCache = new Map(); // channel -> response
  let mapCache = null;

  const head = vizHead;

  function loadingBox() {
    return el('div', { class: 'viz-loading', role: 'status' }, el('span', { class: 'spinner', 'aria-hidden': 'true' }), el('span', { text: t('vizLoading') }));
  }

  // ================================================================== TRENDS
  let tr = null; // live state of the trends view

  function viewTrends(r) {
    document.title = `${t('vizTrends')} · ${t('brand')}`;
    const s = { channel: r.vch || 'all', sel: parseTerms(r.kw), slots: new Map(), data: null, hover: -1, pinned: null, table: false, moments: null };
    tr = s;
    s.wrap = el('section', { class: 'viz viz-trends', 'aria-labelledby': 'viz-h' }, head('trends'));
    s.body = el('div', { class: 'viz-body' }, loadingBox());
    s.wrap.append(s.body);
    content.replaceChildren(s.wrap);
    loadTrends(s);
  }

  async function loadTrends(s) {
    const cached = trendsCache.get(s.channel);
    if (cached) { ready(s, cached); return; }
    const ctrl = deps.newController();
    try {
      const body = await backend.vizTrends({ channel: s.channel }, ctrl.signal);
      const data = cleanTrends(body);
      if (!data) throw new ApiError('http', 'bad trends');
      trendsCache.set(s.channel, data);
      if (tr === s) ready(s, data);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (tr !== s) return;
      s.body.replaceChildren(deps.notice(err instanceof ApiError ? err : new ApiError('network'), { onRetry: () => { s.body.replaceChildren(loadingBox()); loadTrends(s); } }));
    } finally {
      deps.releaseController(ctrl);
    }
  }

  function cleanTrends(b) {
    if (!b || !Array.isArray(b.periods) || !Array.isArray(b.terms)) return null;
    const periods = b.periods.filter((p) => p && PERIOD_RE.test(p.id)).map((p) => ({ id: p.id, videos: Math.max(0, Math.floor(Number(p.videos) || 0)) }));
    if (periods.length < 2 || periods.length !== b.periods.length) return null;
    const terms = b.terms.filter((x) => x && TERM_RE.test(x.id) && Array.isArray(x.videos) && x.videos.length === periods.length).map((x) => {
      const videos = x.videos.map((v) => Math.max(0, Math.floor(Number(v) || 0)));
      const share = videos.map((v, i) => (periods[i].videos ? v / periods[i].videos : 0));
      return { id: x.id, label: { ko: String(x.label && x.label.ko || x.id).slice(0, 24), en: String(x.label && x.label.en || x.id).slice(0, 32) }, videos, share, total: Math.max(0, Math.floor(Number(x.total) || 0)) };
    });
    const ids = new Set(terms.map((x) => x.id));
    const def = (Array.isArray(b.default) ? b.default : []).filter((x) => ids.has(x)).slice(0, MAX_SEL);
    return { periods, terms, byId: new Map(terms.map((x) => [x.id, x])), def };
  }

  function ready(s, data) {
    s.data = data;
    s.sel = s.sel.filter((id) => data.byId.has(id));
    if (!s.sel.length) s.sel = data.def.slice();
    s.sel.forEach((id, i) => s.slots.set(id, i));
    buildTrends(s);
  }

  const freeSlot = (s) => { for (let i = 0; i < MAX_SEL; i += 1) if (![...s.slots.values()].includes(i)) return i; return -1; };
  // Colors are classes (sl-1..sl-8): the CSP forbids inline style attributes.
const color = (s, id) => (s.slots.has(id) ? `sl-${s.slots.get(id) + 1}` : '');
  const ordered = (s) => s.data.terms.filter((x) => s.sel.includes(x.id)); // stacking order = the server's order

  function toggleTerm(s, id) {
    if (s.sel.includes(id)) {
      if (s.sel.length === 1) return;
      s.sel = s.sel.filter((x) => x !== id);
      s.slots.delete(id); // the others keep their colors
    } else {
      if (s.sel.length >= MAX_SEL) { announce(t('trendsMax', MAX_SEL)); return; }
      s.sel = [...s.sel, id];
      s.slots.set(id, freeSlot(s));
    }
    deps.setUrl({ kw: s.sel.join(','), vch: s.channel });
    paintTrends(s);
  }

  function buildTrends(s) {
    const chan = el('fieldset', { class: 'chips chips-seg' },
      el('legend', { class: 'sr-only', text: t('channelLegend') }),
      ...[['all', t('chAll')], ['ko', t('chKo'), 'ch-ko'], ['en', t('chEn'), 'ch-en']].map(([v, label, cls]) =>
        el('label', { class: `chip-radio${cls ? ` ${cls}` : ''}` },
          el('input', { type: 'radio', name: 'viz-ch', value: v, checked: v === s.channel }),
          el('span', {}, cls ? el('span', { class: 'line-dot', 'aria-hidden': 'true' }) : null, el('span', { text: label })))));
    chan.addEventListener('change', (e) => {
      s.channel = e.target.value;
      deps.setUrl({ kw: s.sel.join(','), vch: s.channel });
      s.body.replaceChildren(loadingBox());
      loadTrends(s);
    });
    s.chips = el('div', { class: 'viz-chips', role: 'group', 'aria-label': t('trendsPick', MAX_SEL) });
    s.viewBtn = el('button', { type: 'button', class: 'pill pill-quiet viz-toggle', onclick: () => { s.table = !s.table; paintTrends(s); } });
    s.chartBox = el('div', { class: 'viz-chart' });
    s.tip = el('div', { class: 'viz-tip', hidden: true });
    s.chartWrap = el('figure', { class: 'viz-figure' }, s.chartBox, s.tip,
      el('figcaption', { class: 'viz-caption' }, icon('info'), el('span', { text: t('trendsBasis') })));
    s.momentsBox = el('div', { class: 'viz-moments', 'aria-live': 'polite' });
    s.multiples = el('ul', { class: 'viz-multiples', role: 'list' });
    s.body.replaceChildren(
      el('div', { class: 'viz-tools' }, chan, s.viewBtn),
      el('p', { class: 'viz-pick-label', id: 'viz-pick-l', text: t('trendsPick', MAX_SEL) }),
      s.chips,
      s.chartWrap,
      s.momentsBox,
      el('h3', { class: 'viz-sub', text: t('trendsAll') }),
      el('p', { class: 'viz-sub-note', text: t('trendsAllNote') }),
      s.multiples);
    paintTrends(s);
    if (!s.resizeObs) {
      let w = 0;
      s.resizeObs = new ResizeObserver(() => { const nw = s.chartBox.clientWidth; if (nw && Math.abs(nw - w) > 4 && tr === s) { w = nw; drawStream(s); } });
      s.resizeObs.observe(s.chartBox);
    }
  }

  function paintTrends(s) {
    s.chips.replaceChildren(...s.data.terms.map((x) => {
      const on = s.sel.includes(x.id);
      return el('button', { type: 'button', class: 'chip viz-chip', 'aria-pressed': String(on), onclick: () => toggleTerm(s, x.id) },
        el('span', { class: `viz-swatch ${on ? color(s, x.id) : ''}`, 'aria-hidden': 'true' }),
        el('span', { text: pk(x.label) }));
    }));
    s.viewBtn.replaceChildren(icon(s.table ? 'chart' : 'grid'), el('span', { text: t(s.table ? 'vizShowChart' : 'vizShowTable') }));
    if (s.table) drawTable(s); else drawStream(s);
    drawMultiples(s);
  }

  // A smooth path through points whose x only grows (monotone cubic, Fritsch–Carlson).
  function smooth(xs, ys, move = true) {
    const n = xs.length;
    if (n < 2) return '';
    const d = [], m = new Array(n);
    for (let i = 0; i < n - 1; i += 1) d.push((ys[i + 1] - ys[i]) / (xs[i + 1] - xs[i]));
    m[0] = d[0]; m[n - 1] = d[n - 2];
    for (let i = 1; i < n - 1; i += 1) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (d[i - 1] + d[i]) / 2;
    for (let i = 0; i < n - 1; i += 1) {
      if (d[i] === 0) { m[i] = 0; m[i + 1] = 0; continue; }
      const a = m[i] / d[i], b = m[i + 1] / d[i], h = a * a + b * b;
      if (h > 9) { const tt = 3 / Math.sqrt(h); m[i] = tt * a * d[i]; m[i + 1] = tt * b * d[i]; }
    }
    let p = move ? `M${xs[0].toFixed(1)},${ys[0].toFixed(1)}` : `L${xs[0].toFixed(1)},${ys[0].toFixed(1)}`;
    for (let i = 0; i < n - 1; i += 1) {
      const h = (xs[i + 1] - xs[i]) / 3;
      p += `C${(xs[i] + h).toFixed(1)},${(ys[i] + m[i] * h).toFixed(1)} ${(xs[i + 1] - h).toFixed(1)},${(ys[i + 1] - m[i + 1] * h).toFixed(1)} ${xs[i + 1].toFixed(1)},${ys[i + 1].toFixed(1)}`;
    }
    return p;
  }

  function drawStream(s) {
    if (s.table || !s.data) return;
    const { periods } = s.data;
    const terms = ordered(s);
    const W = Math.max(320, s.chartBox.clientWidth || 900);
    const narrow = W < 640;
    const H = narrow ? 300 : 380;
    const pad = { l: 12, r: 12, t: 16, b: 34 };
    const n = periods.length;
    const totals = periods.map((_, i) => terms.reduce((a, x) => a + x.share[i], 0));
    const maxT = Math.max(0.05, ...totals);
    const ky = (H - pad.t - pad.b) / maxT;
    const x = (i) => pad.l + (i * (W - pad.l - pad.r)) / (n - 1);
    const mid = pad.t + (H - pad.t - pad.b) / 2;
    const xs = periods.map((_, i) => x(i));
    // Silhouette baseline: the stack is centred on the middle line.
    const lows = [], highs = [];
    let base = totals.map((tt) => mid - (tt * ky) / 2);
    for (const term of terms) {
      const lo = base;
      const hi = lo.map((v, i) => v + term.share[i] * ky);
      lows.push(lo); highs.push(hi);
      base = hi;
    }
    s.geom = { x, xs, lows, highs, terms, W, H, pad, ky };
    const root = svg('svg', { class: 'viz-svg', viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: 'img', 'aria-labelledby': 'viz-svg-t viz-svg-d' });
    root.append(svg('title', { id: 'viz-svg-t' }, document.createTextNode(t('trendsChartTitle'))));
    root.append(svg('desc', { id: 'viz-svg-d' }, document.createTextNode(summary(s, terms))));
    // Year grid (recessive).
    const grid = svg('g', { class: 'viz-grid', 'aria-hidden': 'true' });
    periods.forEach((p, i) => {
      // A year line at each H1; the first half-year only when it does not crowd the next label.
      if (!p.id.endsWith('H1') && !(i === 0 && x(1) - x(0) > 44)) return;
      const yr = p.id.slice(0, 4);
      grid.append(svg('line', { x1: x(i), x2: x(i), y1: pad.t, y2: H - pad.b }));
      if (!narrow || Number(yr) % 2 === 0) grid.append(svg('text', { x: x(i), y: H - 12, 'text-anchor': i === 0 ? 'start' : 'middle' }, document.createTextNode(yr)));
    });
    root.append(grid);
    const bands = svg('g', { class: 'viz-bands' });
    terms.forEach((term, k) => {
      const d = smooth(xs, highs[k]) + smooth(xs.slice().reverse(), lows[k].slice().reverse(), false) + 'Z';
      bands.append(svg('path', { d, class: `viz-band ${color(s, term.id)}`, 'data-term': term.id }));
    });
    root.append(bands);
    // Direct labels where each band is thickest (text inks, never the series color).
    const labels = svg('g', { class: 'viz-labels', 'aria-hidden': 'true' });
    const placed = [];
    terms.forEach((term, k) => {
      const name = pk(term.label);
      const w = name.length * (/[가-힣]/.test(name) ? 12.5 : 7.5) + 8;
      // Thickest inner point where the label fits inside the band and clear of other labels.
      const cands = [];
      for (let i = 1; i < n - 1; i += 1) cands.push(i);
      cands.sort((a, b) => (highs[k][b] - lows[k][b]) - (highs[k][a] - lows[k][a]));
      for (const i of cands.slice(0, 6)) {
        const th = highs[k][i] - lows[k][i];
        if (th < 16) break;
        const lx = clamp(x(i), pad.l + w / 2, W - pad.r - w / 2);
        const ly = (highs[k][i] + lows[k][i]) / 2;
        const box = { x: lx - w / 2, y: ly - 9, w, h: 18 };
        if (placed.some((b) => box.x < b.x + b.w && box.x + box.w > b.x && box.y < b.y + b.h && box.y + box.h > b.y)) continue;
        placed.push(box);
        labels.append(svg('text', { x: lx, y: ly + 4, 'text-anchor': 'middle' }, document.createTextNode(name)));
        break;
      }
    });
    root.append(labels);
    // Scale key: how tall 10% of the period's videos is.
    const tenPct = 0.1 * ky;
    if (tenPct > 8) {
      const g = svg('g', { class: 'viz-scale', 'aria-hidden': 'true' });
      // Bottom-left: the stream is centred, so that corner stays clear.
      const sx = pad.l + 2, sy = H - pad.b - 8 - tenPct;
      g.append(svg('line', { x1: sx, x2: sx, y1: sy, y2: sy + tenPct }));
      g.append(svg('line', { x1: sx, x2: sx + 4, y1: sy, y2: sy }), svg('line', { x1: sx, x2: sx + 4, y1: sy + tenPct, y2: sy + tenPct }));
      g.append(svg('text', { x: sx + 8, y: sy + tenPct / 2 + 4, 'text-anchor': 'start' }, document.createTextNode(t('trendsScale'))));
      root.append(g);
    }
    s.cross = svg('line', { class: 'viz-cross', y1: pad.t, y2: H - pad.b, x1: -10, x2: -10 });
    root.append(s.cross);
    // Hit layer: the whole plot, so a pointer anywhere reads the nearest half-year.
    const hit = svg('rect', { class: 'viz-hit', x: 0, y: 0, width: W, height: H });
    root.append(hit);
    hit.addEventListener('pointermove', (e) => hover(s, e));
    hit.addEventListener('pointerleave', () => { if (!s.pinned) hideTip(s); });
    hit.addEventListener('click', (e) => { const h = hover(s, e); if (h && h.term) { hideTip(s); openMoments(s, h.term.id, periods[h.i].id); } });
    s.svg = root;
    s.chartBox.replaceChildren(root);
  }

  function summary(s, terms) {
    const { periods } = s.data;
    return terms.map((x) => {
      let best = 0;
      x.share.forEach((v, i) => { if (v > x.share[best]) best = i; });
      return t('trendsPeak', pk(x.label), periodLabel(periods[best].id), pct(x.share[best]));
    }).join(' ');
  }

  function hover(s, e) {
    const g = s.geom;
    if (!g) return null;
    const rect = s.svg.getBoundingClientRect();
    const px = ((e.clientX - rect.left) * g.W) / rect.width;
    const py = ((e.clientY - rect.top) * g.H) / rect.height;
    let i = 0;
    g.xs.forEach((xx, j) => { if (Math.abs(xx - px) < Math.abs(g.xs[i] - px)) i = j; });
    let term = null;
    g.terms.forEach((x, k) => {
      // Interpolate the band edges between the two nearest half-years.
      const j = clamp(Math.floor(((px - g.pad.l) / (g.W - g.pad.l - g.pad.r)) * (g.xs.length - 1)), 0, g.xs.length - 2);
      const f = clamp((px - g.xs[j]) / (g.xs[j + 1] - g.xs[j]), 0, 1);
      const lo = g.lows[k][j] * (1 - f) + g.lows[k][j + 1] * f;
      const hi = g.highs[k][j] * (1 - f) + g.highs[k][j + 1] * f;
      if (py >= lo - 2 && py <= hi + 2) term = x;
    });
    showTip(s, i, term, e.clientX - rect.left, e.clientY - rect.top);
    return { i, term };
  }

  function showTip(s, i, term, mx, my) {
    const g = s.geom;
    const p = s.data.periods[i];
    s.cross.setAttribute('x1', g.xs[i]); s.cross.setAttribute('x2', g.xs[i]);
    for (const b of s.svg.querySelectorAll('.viz-band')) b.classList.toggle('is-dim', !!term && b.dataset.term !== term.id);
    const rows = g.terms.slice().reverse().map((x) => el('li', { class: x === term ? 'is-on' : '' },
      el('span', { class: `viz-swatch ${color(s, x.id)}`, 'aria-hidden': 'true' }),
      el('span', { class: 'viz-tip-name', text: pk(x.label) }),
      el('span', { class: 'viz-tip-val tnum', text: `${pct(x.share[i])}%` }),
      el('span', { class: 'viz-tip-n tnum', text: t('vizVideosN', formatNumber(x.videos[i])) })));
    s.tip.replaceChildren(
      el('p', { class: 'viz-tip-h' }, el('strong', { text: periodLabel(p.id) }), el('span', { class: 'tnum', text: t('vizOfVideos', formatNumber(p.videos)) })),
      el('ul', { role: 'list' }, ...rows),
      el('p', { class: 'viz-tip-hint', text: term ? t('trendsTipOpen', pk(term.label)) : t('trendsTipHint') }));
    s.tip.hidden = false;
    const box = s.chartBox.getBoundingClientRect();
    const tw = s.tip.offsetWidth || 240;
    const left = mx + 16 + tw > box.width ? mx - 16 - tw : mx + 16;
    s.tip.style.left = `${clamp(left, 0, Math.max(0, box.width - tw))}px`;
    s.tip.style.top = `${clamp(my - 20, 0, Math.max(0, box.height - (s.tip.offsetHeight || 160)))}px`;
  }

  function hideTip(s) {
    s.tip.hidden = true;
    if (s.cross) { s.cross.setAttribute('x1', -10); s.cross.setAttribute('x2', -10); }
    if (s.svg) for (const b of s.svg.querySelectorAll('.viz-band')) b.classList.remove('is-dim');
  }

  function drawTable(s) {
    const { periods } = s.data;
    const terms = ordered(s);
    s.tip.hidden = true;
    const table = el('table', { class: 'viz-table' },
      el('caption', { class: 'sr-only', text: t('trendsChartTitle') }),
      el('thead', {}, el('tr', {}, el('th', { scope: 'col', text: t('vizPeriod') }), el('th', { scope: 'col', class: 'tnum', text: t('vizVideosCol') }),
        ...terms.map((x) => el('th', { scope: 'col' }, el('span', { class: `viz-swatch ${color(s, x.id)}`, 'aria-hidden': 'true' }), el('span', { text: pk(x.label) }))))),
      el('tbody', {}, ...periods.slice().reverse().map((p) => {
        const i = periods.indexOf(p);
        return el('tr', {}, el('th', { scope: 'row', text: periodLabel(p.id) }), el('td', { class: 'tnum', text: formatNumber(p.videos) }),
          ...terms.map((x) => el('td', { class: 'tnum' }, x.videos[i]
            ? el('button', { type: 'button', class: 'viz-cell', onclick: () => openMoments(s, x.id, p.id), 'aria-label': t('trendsCellLabel', periodLabel(p.id), pk(x.label), pct(x.share[i]), x.videos[i]) },
              el('span', { text: `${pct(x.share[i])}%` }), el('span', { class: 'viz-cell-n', text: ` ${x.videos[i]}` }))
            : el('span', { class: 'viz-cell-zero', text: '–' }))));
      })));
    s.chartBox.replaceChildren(el('div', { class: 'viz-table-wrap', tabindex: '0', role: 'region', 'aria-label': t('trendsChartTitle') }, table));
  }

  function drawMultiples(s) {
    const { periods } = s.data;
    const W = 160, H = 44;
    s.multiples.replaceChildren(...s.data.terms.map((x) => {
      const on = s.sel.includes(x.id);
      const max = Math.max(0.01, ...x.share);
      const xs = periods.map((_, i) => 2 + (i * (W - 4)) / (periods.length - 1));
      const ys = x.share.map((v) => H - 2 - (v / max) * (H - 6));
      const line = smooth(xs, ys);
      const area = `${line}L${xs[xs.length - 1]},${H}L${xs[0]},${H}Z`;
      let best = 0;
      x.share.forEach((v, i) => { if (v > x.share[best]) best = i; });
      const tiny = svg('svg', { viewBox: `0 0 ${W} ${H}`, class: 'viz-tiny', 'aria-hidden': 'true', preserveAspectRatio: 'none' },
        svg('path', { d: area, class: 'viz-tiny-area' }),
        svg('path', { d: line, class: 'viz-tiny-line' }));
      return el('li', {}, el('button', { type: 'button', class: `viz-mini${on ? ` is-on ${color(s, x.id)}` : ''}`, 'aria-pressed': String(on), onclick: () => toggleTerm(s, x.id) },
        el('span', { class: 'viz-mini-h' }, el('span', { class: 'viz-mini-name', text: pk(x.label) }), el('span', { class: 'viz-mini-total tnum', text: t('vizVideosN', formatNumber(x.total)) })),
        tiny,
        el('span', { class: 'viz-mini-peak', text: t('trendsPeakShort', periodLabel(periods[best].id, { short: true }), pct(x.share[best])) })));
    }));
  }

  // ------------------------------------------------------------------ moments behind a point
  async function openMoments(s, termId, periodId) {
    const term = s.data.byId.get(termId);
    if (!term) return;
    const key = `${termId}|${periodId}|${s.channel}`;
    if (s.moments && s.moments.key === key) { s.momentsBox.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' }); return; }
    const m = { key, term, periodId, phase: 'loading', items: [], total: 0 };
    s.moments = m;
    paintMoments(s);
    const ctrl = deps.newController();
    try {
      const body = await backend.vizMoments(termId, { period: periodId, channel: s.channel, limit: 12 }, ctrl.signal);
      if (s.moments !== m) return;
      m.items = (Array.isArray(body && body.results) ? body.results : []).map((raw, i) => sanitizeSource(raw, i + 1)).filter(Boolean);
      m.total = Math.max(m.items.length, Math.floor(Number(body && body.total) || 0));
      m.phase = 'done';
      player.defineQueue('viz', m.items);
      if (!player.isPlaying()) player.cue('viz');
      paintMoments(s);
      announce(t('momentsHead', periodLabel(periodId), pk(term.label), m.total));
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (s.moments !== m) return;
      m.phase = 'error';
      m.error = err instanceof ApiError ? err : new ApiError('network');
      paintMoments(s);
    } finally {
      deps.releaseController(ctrl);
    }
  }

  function paintMoments(s) {
    const m = s.moments;
    if (!m) { s.momentsBox.replaceChildren(); return; }
    const h = el('div', { class: 'viz-moments-head' },
      el('span', { class: `viz-swatch ${color(s, m.term.id)}`, 'aria-hidden': 'true' }),
      el('h3', { class: 'viz-sub', text: t('momentsTitle', periodLabel(m.periodId), pk(m.term.label)) }),
      el('button', { type: 'button', class: 'tool-btn', 'aria-label': t('close'), onclick: () => { s.moments = null; paintMoments(s); } }, icon('close')));
    if (m.phase === 'loading') { s.momentsBox.replaceChildren(h, loadingBox()); return; }
    if (m.phase === 'error') { s.momentsBox.replaceChildren(h, deps.notice(m.error, { compact: true, onRetry: () => { s.moments = null; openMoments(s, m.term.id, m.periodId); } })); return; }
    const list = el('ul', { class: 'viz-mlist', role: 'list' }, ...m.items.map((it) => {
      const lg = langOf(it.channel);
      return el('li', { class: 'viz-mitem' },
        el('button', { type: 'button', class: 'viz-mthumb', 'data-play-key': momentKey(it), 'data-queue': 'viz', 'aria-label': `${t('play')} ${it.title} ${clock(it.start)}` },
          thumb({ video_id: it.video_id, title: it.title, duration: it.duration, channel: it.channel }, { duration: false })),
        el('div', { class: 'viz-mtext' },
          el('p', { class: 'viz-mtitle', lang: lg, text: it.title }),
          el('p', { class: 'viz-mmeta tnum', text: [it.channel === 'EO Korea' ? 'EO Korea' : 'EO', dateText(it.upload_date)].filter(Boolean).join(' · ') }),
          deps.momentButton(it, 'viz')));
    }));
    s.momentsBox.replaceChildren(h,
      el('p', { class: 'viz-moments-note', text: t('momentsNote', m.total, m.items.length) }),
      list);
    s.momentsBox.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' });
  }

  // ================================================================== MAP
  let mp = null;

  function viewMap(r) {
    document.title = `${t('vizMap')} · ${t('brand')}`;
    const s = { kind: r.mkind || 'all', data: null, k: 1, tx: 0, ty: 0, list: false, focus: null, hoverId: null };
    mp = s;
    s.wrap = el('section', { class: 'viz viz-map', 'aria-labelledby': 'viz-h' }, head('map'),
      el('p', { class: 'p-note is-gallery' }, icon('info'), el('span', { text: t('mapNote') })));
    s.body = el('div', { class: 'viz-body' }, loadingBox());
    s.wrap.append(s.body);
    content.replaceChildren(s.wrap);
    loadMap(s);
  }

  async function loadMap(s) {
    if (mapCache) { readyMap(s, mapCache); return; }
    const ctrl = deps.newController();
    try {
      const body = await backend.vizMap(ctrl.signal);
      const data = cleanMap(body);
      if (!data) throw new ApiError('http', 'bad map');
      mapCache = data;
      if (mp === s) readyMap(s, data);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (mp !== s) return;
      s.body.replaceChildren(deps.notice(err instanceof ApiError ? err : new ApiError('network'), { onRetry: () => { s.body.replaceChildren(loadingBox()); loadMap(s); } }));
    } finally {
      deps.releaseController(ctrl);
    }
  }

  function cleanMap(b) {
    if (!b || !Array.isArray(b.points)) return null;
    const pair = (o, n) => ({ ko: String(o && o.ko || '').slice(0, n), en: String(o && o.en || '').slice(0, n) });
    const points = b.points.filter((p) => p && PID_RE.test(p.id) && Number.isFinite(+p.x) && Number.isFinite(+p.y)).map((p) => ({
      id: p.id, x: clamp(+p.x, 0, 1), y: clamp(+p.y, 0, 1), c: Number.isInteger(p.c) ? p.c : -1,
      name: pair(p.name, 60), company: pair(p.company, 80), tagline: pair(p.tagline, 90),
      kind: KINDS.includes(p.kind) ? p.kind : 'founder', channel: ['ko', 'en', 'both'].includes(p.channel) ? p.channel : 'ko',
      n: Math.max(0, Math.floor(Number(p.n_videos) || 0)), featured: p.featured === true,
      thumb: typeof p.thumb_video_id === 'string' && /^[A-Za-z0-9_-]{11}$/.test(p.thumb_video_id) ? p.thumb_video_id : '',
    })).filter((p) => p.name.ko || p.name.en);
    if (!points.length) return null;
    const clusters = (Array.isArray(b.clusters) ? b.clusters : []).filter((c) => c && Number.isInteger(c.id)).map((c) => ({
      id: c.id, label: pair(c.label, 40), n: Math.max(0, Math.floor(Number(c.n) || 0)),
      x: clamp(+c.x || 0, 0, 1), y: clamp(+c.y || 0, 0, 1),
    })).filter((c) => c.label.ko || c.label.en);
    return { points, clusters, byCluster: new Map(clusters.map((c) => [c.id, c])) };
  }

  function readyMap(s, data) {
    s.data = data;
    const kindChips = el('fieldset', { class: 'chips chips-seg' },
      el('legend', { class: 'sr-only', text: t('kindLegend') }),
      ...[['all', t('kindAll')], ['founder', t('kindFounder')], ['ceo', t('kindCeo')], ['investor', t('kindInvestor')]].map(([v, label], i) =>
        el('label', { class: 'chip-radio' },
          el('input', { type: 'radio', name: 'map-kind', value: v, checked: v === s.kind }),
          el('span', {}, i ? el('span', { class: `viz-dot k-${v}`, 'aria-hidden': 'true' }) : null, el('span', { text: label })))));
    kindChips.addEventListener('change', (e) => { s.kind = e.target.value; deps.setUrl({ mkind: s.kind }); paintPoints(s); if (s.list) drawList(s); });
    s.search = el('input', { type: 'search', class: 'lib-input', id: 'map-q', maxlength: '60', autocomplete: 'off', placeholder: t('mapSearch'), list: 'map-names' });
    const names = el('datalist', { id: 'map-names' }, ...data.points.map((p) => el('option', { value: pk(p.name) })));
    const form = el('form', { class: 'lib-search viz-find', role: 'search', novalidate: true, 'aria-label': t('mapSearch') },
      el('label', { class: 'sr-only', for: 'map-q', text: t('mapSearch') }), icon('search', 'lib-search-icon'), s.search, names,
      el('button', { type: 'submit', class: 'pill pill-quiet' }, el('span', { text: t('mapFind') })));
    form.addEventListener('submit', (e) => { e.preventDefault(); findPerson(s, s.search.value); });
    s.viewBtn = el('button', { type: 'button', class: 'pill pill-quiet viz-toggle', onclick: () => { s.list = !s.list; layoutMap(s); } });
    s.stage = el('div', { class: 'map-stage' });
    s.card = el('div', { class: 'map-card', hidden: true });
    s.zoom = el('div', { class: 'map-zoom', role: 'group', 'aria-label': t('mapZoom') },
      el('button', { type: 'button', class: 'tool-btn', 'aria-label': t('mapZoomIn'), onclick: () => zoomBy(s, 1.6) }, icon('plus')),
      el('button', { type: 'button', class: 'tool-btn', 'aria-label': t('mapZoomOut'), onclick: () => zoomBy(s, 1 / 1.6) }, el('span', { class: 'map-minus', 'aria-hidden': 'true', text: '−' })),
      el('button', { type: 'button', class: 'tool-btn', 'aria-label': t('mapReset'), onclick: () => resetView(s) }, icon('retry')));
    s.frame = el('figure', { class: 'viz-figure map-frame' }, s.stage, s.zoom, s.card,
      el('figcaption', { class: 'viz-caption' }, icon('info'), el('span', { text: t('mapHow') })));
    s.listBox = el('div', { class: 'map-list' });
    s.body.replaceChildren(el('div', { class: 'viz-tools' }, form, kindChips, s.viewBtn), s.frame, s.listBox);
    buildStage(s);
    layoutMap(s);
    if (!s.resizeObs) {
      let w = 0;
      s.resizeObs = new ResizeObserver(() => { const nw = s.stage.clientWidth; if (nw && Math.abs(nw - w) > 4 && mp === s) { w = nw; sizeStage(s); } });
      s.resizeObs.observe(s.stage);
    }
  }

  function layoutMap(s) {
    s.viewBtn.replaceChildren(icon(s.list ? 'person' : 'grid'), el('span', { text: t(s.list ? 'mapShowMap' : 'mapShowList') }));
    s.frame.hidden = s.list;
    s.listBox.hidden = !s.list;
    if (s.list) drawList(s); else sizeStage(s);
  }

  function buildStage(s) {
    s.svg = svg('svg', { class: 'map-svg', role: 'img', 'aria-label': t('mapAria', s.data.points.length, s.data.clusters.length) });
    s.gIslands = svg('g', { class: 'map-islands', 'aria-hidden': 'true' });
    s.gPoints = svg('g', { class: 'map-points' });
    s.gNames = svg('g', { class: 'map-names', 'aria-hidden': 'true' });
    s.gLabels = svg('g', { class: 'map-labels' });
    s.svg.append(s.gIslands, s.gPoints, s.gNames, s.gLabels);
    s.dots = s.data.points.map((p) => {
      const c = svg('circle', { class: `map-dot k-${p.kind}`, r: 4.5 });
      s.gPoints.append(c);
      return c;
    });
    s.labelEls = s.data.clusters.map((c) => {
      const g = svg('g', { class: 'map-label', tabindex: '0', role: 'button', 'aria-label': t('mapIslandAria', pk(c.label), c.n) });
      g.append(svg('text', {}, document.createTextNode(pk(c.label))), svg('text', { class: 'map-label-n', dy: 15 }, document.createTextNode(t('mapIslandN', c.n))));
      const zoomTo = () => focusXY(s, c.x, c.y, 2.6);
      const lit = (on) => { const h = s.hullEls && s.hullEls.get(c.id); if (h) h.classList.toggle('is-lit', on); };
      g.addEventListener('pointerenter', () => lit(true));
      g.addEventListener('pointerleave', () => lit(false));
      g.addEventListener('focus', () => lit(true));
      g.addEventListener('blur', () => lit(false));
      g.addEventListener('click', zoomTo);
      g.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); zoomTo(); } });
      s.gLabels.append(g);
      return g;
    });
    s.stage.replaceChildren(s.svg);
    // Pointer: drag pans, wheel zooms, hover shows the nearest person, click opens them.
    let drag = null;
    s.svg.addEventListener('pointerdown', (e) => {
      if (e.target.closest('.map-label')) return;
      drag = { x: e.clientX, y: e.clientY, tx: s.tx, ty: s.ty, moved: false, id: e.pointerId };
    });
    s.svg.addEventListener('pointermove', (e) => {
      if (drag && drag.id === e.pointerId) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (!drag.moved && Math.hypot(dx, dy) > 4) { drag.moved = true; s.svg.setPointerCapture(e.pointerId); s.svg.classList.add('is-drag'); }
        if (drag.moved) { s.tx = drag.tx + dx; s.ty = drag.ty + dy; schedule(s); return; }
      }
      if (e.pointerType === 'mouse') hoverMap(s, e);
    });
    const end = (e) => {
      if (!drag || drag.id !== e.pointerId) return;
      const was = drag.moved;
      drag = null;
      s.svg.classList.remove('is-drag');
      if (!was && !e.target.closest('.map-label')) {
        const p = nearest(s, e, e.pointerType === 'mouse' ? 14 : 22);
        if (p && e.pointerType === 'mouse') { deps.go(p.id); return; }
        if (p) showCard(s, p, true); else hideCard(s);
      }
    };
    s.svg.addEventListener('pointerup', end);
    s.svg.addEventListener('pointercancel', () => { drag = null; s.svg.classList.remove('is-drag'); });
    s.svg.addEventListener('pointerleave', () => { if (!s.cardPinned) hideCard(s); });
    s.svg.addEventListener('wheel', (e) => {
      e.preventDefault();
      const rect = s.svg.getBoundingClientRect();
      zoomAt(s, e.clientX - rect.left, e.clientY - rect.top, Math.exp(-e.deltaY * 0.0015));
    }, { passive: false });
  }

  function sizeStage(s) {
    if (!s.svg || s.list) return;
    const W = Math.max(320, s.stage.clientWidth || 900);
    const H = Math.round(clamp(W * 0.62, 360, 680));
    s.W = W; s.H = H;
    s.svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
    s.svg.setAttribute('width', W);
    s.svg.setAttribute('height', H);
    // Base fit: the unit square inside the stage with a margin.
    const m = 36;
    s.base = { s: Math.min(W - 2 * m, H - 2 * m), ox: (W - Math.min(W - 2 * m, H - 2 * m)) / 2, oy: m };
    s.base.ox = (W - s.base.s) / 2;
    s.base.oy = (H - s.base.s) / 2;
    paintPoints(s);
  }

  const sx = (s, x) => (s.base.ox + x * s.base.s) * s.k + s.tx;
  const sy = (s, y) => (s.base.oy + y * s.base.s) * s.k + s.ty;

  let raf = 0;
  function schedule(s) {
    if (raf) return;
    raf = requestAnimationFrame(() => { raf = 0; if (mp === s) paintPoints(s); });
  }

  function zoomAt(s, mx, my, f) {
    const k = clamp(s.k * f, 1, 12);
    const r = k / s.k;
    s.tx = mx - (mx - s.tx) * r;
    s.ty = my - (my - s.ty) * r;
    s.k = k;
    if (k === 1) { s.tx = 0; s.ty = 0; }
    schedule(s);
  }
  const zoomBy = (s, f) => zoomAt(s, s.W / 2, s.H / 2, f);
  function resetView(s) { s.k = 1; s.tx = 0; s.ty = 0; hideCard(s); schedule(s); }
  function focusXY(s, x, y, k) {
    s.k = Math.max(s.k, k);
    s.tx = s.W / 2 - (s.base.ox + x * s.base.s) * s.k;
    s.ty = s.H / 2 - (s.base.oy + y * s.base.s) * s.k;
    schedule(s);
  }

  const visible = (s, p) => s.kind === 'all' || p.kind === s.kind;

  function paintPoints(s) {
    if (!s.base) return;
    const { points } = s.data;
    points.forEach((p, i) => {
      const c = s.dots[i];
      c.setAttribute('cx', sx(s, p.x).toFixed(1));
      c.setAttribute('cy', sy(s, p.y).toFixed(1));
      c.classList.toggle('is-dim', !visible(s, p));
      c.classList.toggle('is-focus', s.focus === p.id || s.hoverId === p.id);
    });
    paintHulls(s);
    // Island labels fade out once zoomed in far enough to read names.
    // Island labels: biggest islands first; a label that would overlap one already placed is hidden.
    const placed = [];
    s.data.clusters.map((c, i) => [c, i]).sort((a, b) => b[0].n - a[0].n).forEach(([c, i]) => {
      const x = sx(s, c.x), y = sy(s, c.y);
      // Measured width of the label's own text (cached; reset when the language changes).
      const el0 = s.labelEls[i];
      if (!el0._w) { try { el0._w = el0.firstChild.getBBox().width; } catch { el0._w = 0; } }
      const w = (el0._w || pk(c.label).length * 7) + 6;
      const box = { x: x - w / 2, y: y - 13, w, h: 30 };
      const clash = placed.some((b) => box.x < b.x + b.w && box.x + box.w > b.x && box.y < b.y + b.h && box.y + box.h > b.y);
      if (!clash) placed.push(box);
      s.labelEls[i].classList.toggle('is-hidden', clash);
      s.labelEls[i].setAttribute('transform', `translate(${x.toFixed(1)},${y.toFixed(1)})`);
    });
    // Touch: the page scrolls over an unzoomed map; once zoomed, a drag pans it.
    s.svg.classList.toggle('is-zoomed', s.k > 1);
    s.gLabels.classList.toggle('is-faint', s.k >= 2.2);
    paintNames(s);
    if (s.cardFor) placeCard(s, s.cardFor);
  }

  // Each island as a soft rounded region: its members' convex hull, padded by a wide
  // round-joined stroke of the same fill.
  function hull(pts) {
    const p = pts.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    if (p.length < 3) return p;
    const cross = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
    const lo = [], up = [];
    for (const q of p) { while (lo.length >= 2 && cross(lo[lo.length - 2], lo[lo.length - 1], q) <= 0) lo.pop(); lo.push(q); }
    for (const q of p.slice().reverse()) { while (up.length >= 2 && cross(up[up.length - 2], up[up.length - 1], q) <= 0) up.pop(); up.push(q); }
    return lo.slice(0, -1).concat(up.slice(0, -1));
  }
  function paintHulls(s) {
    if (!s.hullEls) {
      s.hullEls = new Map(s.data.clusters.map((c) => {
        const path = svg('path', { class: 'map-hull' });
        s.gIslands.append(path);
        return [c.id, path];
      }));
    }
    const groups = new Map();
    for (const p of s.data.points) {
      if (!groups.has(p.c)) groups.set(p.c, []);
      groups.get(p.c).push([sx(s, p.x), sy(s, p.y)]);
    }
    for (const [cid, path] of s.hullEls) {
      const h = hull(groups.get(cid) || []);
      path.setAttribute('d', h.length >= 3 ? `M${h.map((q) => `${q[0].toFixed(1)},${q[1].toFixed(1)}`).join('L')}Z` : '');
    }
  }

  // Names next to points when zoomed in: greedy, most-interviewed first, no overlaps.
  function paintNames(s) {
    s.gNames.replaceChildren();
    if (s.k < 2.2) return;
    const boxes = [];
    const cand = s.data.points.filter((p) => visible(s, p)).map((p) => ({ p, x: sx(s, p.x), y: sy(s, p.y) }))
      .filter((o) => o.x > -20 && o.x < s.W + 20 && o.y > -10 && o.y < s.H + 10)
      .sort((a, b) => (b.p.featured - a.p.featured) || (b.p.n - a.p.n));
    let shown = 0;
    for (const o of cand) {
      if (shown >= 140) break;
      const label = pk(o.p.name);
      const w = label.length * (/[가-힣]/.test(label) ? 12 : 7) + 4, h = 15;
      const box = { x: o.x + 8, y: o.y - h / 2, w, h };
      if (box.x + w > s.W) { box.x = o.x - 8 - w; }
      if (boxes.some((b) => box.x < b.x + b.w && box.x + box.w > b.x && box.y < b.y + b.h && box.y + box.h > b.y)) continue;
      boxes.push(box);
      s.gNames.append(svg('text', { x: box.x + (box.x < o.x ? w : 0), y: o.y + 4, 'text-anchor': box.x < o.x ? 'end' : 'start' }, document.createTextNode(label)));
      shown += 1;
    }
  }

  function nearest(s, e, radius) {
    const rect = s.svg.getBoundingClientRect();
    const mx = ((e.clientX - rect.left) * s.W) / rect.width;
    const my = ((e.clientY - rect.top) * s.H) / rect.height;
    let best = null, bd = radius * radius;
    for (const p of s.data.points) {
      if (!visible(s, p)) continue;
      const dx = sx(s, p.x) - mx, dy = sy(s, p.y) - my, d = dx * dx + dy * dy;
      if (d < bd) { bd = d; best = p; }
    }
    return best;
  }

  function hoverMap(s, e) {
    const p = nearest(s, e, 16);
    s.svg.classList.toggle('is-pointing', !!p);
    if (p) showCard(s, p, false);
    else if (!s.cardPinned) hideCard(s);
  }

  function showCard(s, p, pinned) {
    s.cardPinned = pinned;
    s.hoverId = p.id;
    if (s.cardFor !== p) {
      s.cardFor = p;
      const island = s.data.byCluster.get(p.c);
      const kindLabel = t(p.kind === 'investor' ? 'kindInvestor' : p.kind === 'ceo' ? 'kindCeo' : 'kindFounder');
      s.card.replaceChildren(
        el('div', { class: 'map-card-top' },
          p.thumb ? el('img', { class: 'map-card-img', src: `https://i.ytimg.com/vi/${p.thumb}/mqdefault.jpg`, alt: '', decoding: 'async', referrerpolicy: 'no-referrer' })
            : el('span', { class: 'map-card-img is-initials', 'aria-hidden': 'true', text: initials(pk(p.name)) }),
          el('div', {},
            el('p', { class: 'map-card-name', text: pk(p.name) }),
            el('p', { class: 'map-card-sub', text: [pk(p.company), kindLabel].filter(Boolean).join(' · ') }))),
        p.tagline.ko || p.tagline.en ? el('p', { class: 'map-card-tag', text: `“${pk(p.tagline)}”` }) : null,
        el('p', { class: 'map-card-meta' }, island ? el('span', { text: pk(island.label) }) : null, el('span', { class: 'tnum', text: t('vizVideosN', formatNumber(p.n)) })),
        el('div', { class: 'map-card-actions' },
          el('a', { class: 'btn btn-line map-card-go', href: deps.personaHref(p.id), 'data-nav': true }, icon('chat'), el('span', { text: t('mapTalk') })),
          el('a', { class: 'btn btn-quiet map-card-go', href: `?viz=compare&ids=${encodeURIComponent(p.id)}`, 'data-nav': true }, icon('grid'), el('span', { text: t('compareWith') }))));
    }
    s.card.hidden = false;
    s.card.classList.toggle('is-pinned', pinned);
    placeCard(s, p);
    paintFocus(s);
  }

  function placeCard(s, p) {
    const x = sx(s, p.x), y = sy(s, p.y);
    const rect = s.svg.getBoundingClientRect();
    const scale = rect.width / s.W || 1;
    const cw = s.card.offsetWidth || 260, ch = s.card.offsetHeight || 150;
    let left = x * scale + 14;
    if (left + cw > rect.width) left = x * scale - 14 - cw;
    s.card.style.left = `${clamp(left, 4, Math.max(4, rect.width - cw - 4))}px`;
    s.card.style.top = `${clamp(y * scale - ch / 2, 4, Math.max(4, rect.height - ch - 4))}px`;
  }

  function hideCard(s) {
    s.card.hidden = true;
    s.cardFor = null;
    s.cardPinned = false;
    s.hoverId = null;
    paintFocus(s);
  }

  function paintFocus(s) {
    s.data.points.forEach((p, i) => s.dots[i].classList.toggle('is-focus', s.focus === p.id || s.hoverId === p.id));
  }

  function findPerson(s, q) {
    const f = String(q || '').trim().toLowerCase();
    if (!f) return;
    const hit = s.data.points.find((p) => [p.name.ko, p.name.en].some((n) => n.toLowerCase() === f))
      || s.data.points.find((p) => [p.name.ko, p.name.en, p.company.ko, p.company.en].some((n) => n && n.toLowerCase().includes(f)));
    if (!hit) { announce(t('mapNotFound', q)); deps.toast(t('mapNotFound', q)); return; }
    if (s.list) { s.list = false; layoutMap(s); }
    if (!visible(s, hit)) { s.kind = 'all'; for (const i of s.body.querySelectorAll('input[name="map-kind"]')) i.checked = i.value === 'all'; }
    s.focus = hit.id;
    focusXY(s, hit.x, hit.y, 3.2);
    requestAnimationFrame(() => showCard(s, hit, true));
    announce(t('mapFound', pk(hit.name)));
  }

  function drawList(s) {
    const groups = new Map();
    for (const p of s.data.points) {
      if (!visible(s, p)) continue;
      if (!groups.has(p.c)) groups.set(p.c, []);
      groups.get(p.c).push(p);
    }
    const order = [...groups.keys()].sort((a, b) => groups.get(b).length - groups.get(a).length);
    s.listBox.replaceChildren(...order.map((cid) => {
      const c = s.data.byCluster.get(cid);
      const people = groups.get(cid).sort((a, b) => (b.n - a.n) || pk(a.name).localeCompare(pk(b.name)));
      return el('section', { class: 'map-group' },
        el('h3', { class: 'viz-sub' }, el('span', { text: c ? pk(c.label) : t('mapUngrouped') }), el('span', { class: 'map-group-n tnum', text: t('mapIslandN', people.length) })),
        el('ul', { class: 'map-people', role: 'list' }, ...people.map((p) => el('li', {},
          el('a', { href: deps.personaHref(p.id), 'data-nav': true },
            el('span', { class: `viz-dot k-${p.kind}`, 'aria-hidden': 'true' }),
            el('span', { class: 'map-people-name', text: pk(p.name) }),
            pk(p.company) ? el('span', { class: 'map-people-co', text: pk(p.company) }) : null)))));
    }));
  }

  return {
    viewTrends,
    viewMap,
    leave() { tr = null; mp = null; },
    relabel(r) { if (r.viz === 'map') viewMap(r); else viewTrends(r); },
  };
}
