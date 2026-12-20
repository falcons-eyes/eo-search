// v5 views built from insights.json (one AI pass over each person's profile, every item
// checked against the profile and its scene):
//   "논쟁 지도"  where people stand on eight founder debates, each dot a real scene;
//   "창업 여정"  the stories they tell, by stage, and by year where the year is on record;
//   "회사 연결망" companies two or more people name (founded, worked at, invested in, ...).
// Plain HTML/SVG, no chart library. Kind colors match the map (--s1..--s3); stage colors
// use the validated categorical slots in fixed order.
import { el, icon, announce, clock, langOf, scrollBehavior } from './dom.js';
import { t, formatNumber } from './i18n.js';
import { ApiError } from './api.js';
import * as player from './player.js';
import { PID_RE, KINDS, pk } from './personas.js';
import { vizHead } from './insights.js';

const SVG = 'http://www.w3.org/2000/svg';
const svg = (tag, attrs = {}, ...kids) => {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined && v !== false) n.setAttribute(k, String(v));
  for (const c of kids.flat()) if (c) n.append(c);
  return n;
};
const QUEUE = 'pviz';
const VID = /^[A-Za-z0-9_-]{11}$/;
const str = (x, n) => (typeof x === 'string' ? x.slice(0, n) : '');
const pair = (o, n) => ({ ko: str(o && o.ko, n), en: str(o && o.en, n) });
const kindOf = (k) => (KINDS.includes(k) ? k : 'founder');
const kindLabel = (k) => t(k === 'investor' ? 'kindInvestor' : k === 'ceo' ? 'kindCeo' : 'kindFounder');

function who(raw) {
  if (!raw || !PID_RE.test(raw.id || '')) return null;
  return { id: raw.id, name: pair(raw.name, 60), company: pair(raw.company, 80), kind: kindOf(raw.kind), thumb: VID.test(raw.thumb || '') ? raw.thumb : '' };
}

function evidence(raw) {
  if (!raw || !VID.test(raw.video_id || '')) return null;
  const start = Math.max(0, Math.floor(Number(raw.start) || 0));
  return {
    kind: ['belief', 'story', 'quote'].includes(raw.kind) ? raw.kind : 'belief',
    text: pair(raw.text, 300), video_id: raw.video_id, start,
    title: str(raw.title, 300), channel: raw.channel === 'EO Korea' ? 'EO Korea' : 'EO',
  };
}

const momentOf = (ev) => ({
  video_id: ev.video_id, start: ev.start, end: ev.start + 45, title: ev.title, channel: ev.channel,
  upload_date: '', duration: null, snippet: '', chunk_id: `pv:${ev.video_id}@${ev.start}`,
});

function playBtn(ev) {
  const m = momentOf(ev);
  return el('button', { type: 'button', class: 'pf-play', 'data-play-key': m.chunk_id, 'data-queue': QUEUE },
    icon('play'), el('span', { class: 'tnum', text: clock(m.start) }),
    el('span', { class: 'sr-only', lang: langOf(m.channel), text: ` ${t('playFrom', clock(m.start))}: ${m.title}` }));
}

/**
 * deps: { backend, content, newController, releaseController, notice, personaHref(id) }
 */
export function createPeopleViz(deps) {
  const { backend, content } = deps;
  const cache = new Map(); // which -> clean data
  let st = null;

  function loading() {
    return el('div', { class: 'viz-loading', role: 'status' }, el('span', { class: 'spinner', 'aria-hidden': 'true' }), el('span', { text: t('vizLoading') }));
  }

  function view(r) {
    const which = r.viz;
    const key = { debates: 'vizDebates', journeys: 'vizJourneys', network: 'vizNetwork' }[which];
    document.title = `${t(key)} · ${t('brand')}`;
    const s = { which, kind: 'all', list: false, sel: null };
    st = s;
    s.wrap = el('section', { class: `viz viz-${which}`, 'aria-labelledby': 'viz-h' }, vizHead(which),
      el('p', { class: 'p-note' }, icon('info'), el('span', { text: t('pvNote') })));
    s.body = el('div', { class: 'viz-body' }, loading());
    s.wrap.append(s.body);
    content.replaceChildren(s.wrap);
    load(s);
  }

  async function load(s) {
    if (cache.has(s.which)) { ready(s, cache.get(s.which)); return; }
    const ctrl = deps.newController();
    try {
      const fn = { debates: backend.vizDebates, journeys: backend.vizJourneys, network: backend.vizNetwork }[s.which];
      const data = clean(s.which, await fn(ctrl.signal));
      if (!data) throw new ApiError('http', 'bad body');
      cache.set(s.which, data);
      if (st === s) ready(s, data);
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      if (st !== s) return;
      s.body.replaceChildren(deps.notice(err instanceof ApiError ? err : new ApiError('network'), { onRetry: () => { s.body.replaceChildren(loading()); load(s); } }));
    } finally {
      deps.releaseController(ctrl);
    }
  }

  function clean(which, body) {
    if (!body || typeof body !== 'object') return null;
    if (which === 'debates') {
      const axes = (Array.isArray(body.axes) ? body.axes : []).slice(0, 12).map((a) => ({
        id: str(a && a.id, 20), left: pair(a && a.left, 40), right: pair(a && a.right, 40),
        people: (Array.isArray(a && a.people) ? a.people : []).slice(0, 700).map((p) => {
          const w = who(p);
          const ev = evidence(p && p.evidence);
          const pos = Math.round(Number(p && p.pos));
          return w && ev && pos >= -2 && pos <= 2 ? { ...w, pos, ev } : null;
        }).filter(Boolean),
      })).filter((a) => a.id);
      return { axes };
    }
    if (which === 'journeys') {
      const stages = (Array.isArray(body.stages) ? body.stages : []).slice(0, 12).map((x) => ({ id: str(x && x.id, 20), label: pair(x && x.label, 30) })).filter((x) => x.id);
      const ids = new Set(stages.map((x) => x.id));
      const people = (Array.isArray(body.people) ? body.people : []).slice(0, 800).map((p) => {
        const w = who(p);
        if (!w) return null;
        const events = (Array.isArray(p.events) ? p.events : []).slice(0, 12).map((e) => {
          const ev = evidence(e);
          const y = Number(e && e.year);
          return ev && ids.has(e.stage) ? { ...ev, stage: e.stage, year: Number.isInteger(y) && y >= 1970 && y <= 2030 ? y : null } : null;
        }).filter(Boolean);
        return events.length ? { ...w, events } : null;
      }).filter(Boolean);
      return { stages, people };
    }
    const orgs = (Array.isArray(body.orgs) ? body.orgs : []).slice(0, 400).map((o) => ({ id: str(o && o.id, 60), name: pair(o && o.name, 60), n: Math.max(0, Math.floor(Number(o && o.n) || 0)) })).filter((o) => o.id);
    const people = (Array.isArray(body.people) ? body.people : []).slice(0, 800).map(who).filter(Boolean);
    const oset = new Set(orgs.map((o) => o.id)), pset = new Set(people.map((p) => p.id));
    const RELS = ['founded', 'worked', 'invested', 'studied', 'acquired', 'backed'];
    const links = (Array.isArray(body.links) ? body.links : []).slice(0, 3000)
      .filter((l) => l && oset.has(l.org) && pset.has(l.person))
      .map((l) => ({ org: l.org, person: l.person, rel: (Array.isArray(l.rel) ? l.rel : []).filter((x) => RELS.includes(x)) }));
    return { orgs, people, links };
  }

  function ready(s, data) {
    s.data = data;
    if (s.which === 'debates') paintDebates(s);
    else if (s.which === 'journeys') paintJourneys(s);
    else paintNetwork(s);
  }

  function kindChips(s, onChange) {
    const f = el('fieldset', { class: 'chips chips-seg' },
      el('legend', { class: 'sr-only', text: t('kindLegend') }),
      ...[['all', t('kindAll')], ...KINDS.map((k) => [k, kindLabel(k)])].map(([v, label], i) =>
        el('label', { class: 'chip-radio' },
          el('input', { type: 'radio', name: `pv-kind-${s.which}`, value: v, checked: v === s.kind }),
          el('span', {}, i ? el('span', { class: `viz-dot k-${v}`, 'aria-hidden': 'true' }) : null, el('span', { text: label })))));
    f.addEventListener('change', (e) => { s.kind = e.target.value; onChange(); });
    return f;
  }

  function personLinks(p, ev) {
    return el('div', { class: 'pv-actions' },
      ev ? playBtn(ev) : null,
      el('a', { class: 'btn btn-line btn-sm', href: deps.personaHref(p.id), 'data-nav': true }, icon('chat'), el('span', { text: t('mapTalk') })),
      el('a', { class: 'btn btn-quiet btn-sm', href: `?viz=compare&ids=${encodeURIComponent(p.id)}`, 'data-nav': true }, icon('grid'), el('span', { text: t('compareWith') })));
  }

  // ================================================================== DEBATES
  const SIDES = [-2, -1, 0, 1, 2];

  function paintDebates(s) {
    const { axes } = s.data;
    const controls = el('div', { class: 'viz-tools' }, kindChips(s, () => paintDebates(s)),
      el('button', { type: 'button', class: 'pill pill-quiet viz-toggle', onclick: () => { s.list = !s.list; paintDebates(s); } },
        icon(s.list ? 'chart' : 'grid'), el('span', { text: t(s.list ? 'vizShowChart' : 'vizShowTable') })));
    const sections = axes.map((a) => debateAxis(s, a));
    const allQ = axes.flatMap((a) => a.people.map((p) => momentOf(p.ev)));
    player.defineQueue(QUEUE, allQ);
    s.body.replaceChildren(controls, el('div', { class: 'dbt-list' }, ...sections));
  }

  function sideLabel(a, pos) {
    if (pos === 0) return t('dbtBoth');
    const pole = pk(pos < 0 ? a.left : a.right);
    return Math.abs(pos) === 2 ? t('dbtStrong', pole) : t('dbtLean', pole);
  }

  function debateAxis(s, a) {
    const people = a.people.filter((p) => s.kind === 'all' || p.kind === s.kind);
    const hid = `dbt-${a.id}`;
    const detail = el('div', { class: 'dbt-detail', hidden: true, 'aria-live': 'polite' });
    const counts = { l: people.filter((p) => p.pos < 0).length, b: people.filter((p) => p.pos === 0).length, r: people.filter((p) => p.pos > 0).length };
    const head = el('div', { class: 'dbt-head' },
      el('h3', { class: 'dbt-title', id: hid },
        el('span', { class: 'dbt-pole is-left', text: pk(a.left) }), el('span', { class: 'dbt-vs', 'aria-hidden': 'true', text: '↔' }),
        el('span', { class: 'sr-only', text: ` ${t('dbtVs')} ` }), el('span', { class: 'dbt-pole is-right', text: pk(a.right) })),
      el('p', { class: 'dbt-count tnum', text: t('dbtCounts', counts.l, counts.b, counts.r) }));
    const show = (p, btn) => {
      for (const b of s.body.querySelectorAll('.dbt-dot.is-on')) b.classList.remove('is-on');
      if (btn) btn.classList.add('is-on');
      detail.hidden = false;
      detail.replaceChildren(
        el('p', { class: 'dbt-who' }, el('a', { href: deps.personaHref(p.id), 'data-nav': true, text: pk(p.name) }),
          el('span', { class: 'dbt-co', text: [pk(p.company), kindLabel(p.kind)].filter(Boolean).join(' · ') }),
          el('span', { class: 'dbt-side', text: sideLabel(a, p.pos) })),
        el('blockquote', { class: 'dbt-quote', lang: p.ev.kind === 'quote' ? langOf(p.ev.channel) : null, text: pk(p.ev.text) }),
        personLinks(p, p.ev));
    };
    // Nobody on this axis said "both": leave the middle column out instead of drawing an empty lane.
    const sides = people.some((p) => p.pos === 0) ? SIDES : SIDES.filter((pos) => pos !== 0);
    let body;
    if (s.list) {
      body = el('div', { class: 'dbt-cols is-list' }, ...sides.map((pos) => {
        const here = people.filter((p) => p.pos === pos);
        return el('div', { class: 'dbt-col' },
          el('h4', { class: 'dbt-col-h', text: `${sideLabel(a, pos)} (${here.length})` }),
          here.length ? el('ul', { class: 'dbt-names', role: 'list' }, ...here.map((p) => el('li', {},
            el('button', { type: 'button', class: 'text-link', onclick: () => show(p, null) }, el('span', { text: pk(p.name) })),
            pk(p.company) ? el('span', { class: 'dbt-co', text: ` · ${pk(p.company)}` }) : null))) : el('p', { class: 'cmp-none', text: '—' }));
      }));
    } else {
      body = el('div', { class: `dbt-track${sides.length < SIDES.length ? ' no-mid' : ''}`, role: 'group', 'aria-labelledby': hid },
        ...sides.map((pos) => {
          const here = people.filter((p) => p.pos === pos);
          return el('div', { class: `dbt-col pos-${pos + 2}` },
            el('span', { class: 'dbt-col-h', 'aria-hidden': 'true', text: t(pos === 0 ? 'dbtBothShort' : Math.abs(pos) === 2 ? 'dbtStrongShort' : 'dbtLeanShort') }),
            el('div', { class: 'dbt-dots' }, ...here.map((p) => {
              const b = el('button', { type: 'button', class: `dbt-dot k-${p.kind}`, 'aria-label': `${pk(p.name)}, ${sideLabel(a, p.pos)}`, title: pk(p.name) });
              b.addEventListener('click', () => show(p, b));
              return b;
            })));
        }));
    }
    return el('section', { class: 'dbt-axis', 'aria-labelledby': hid }, head, body, detail);
  }

  // ================================================================== JOURNEYS
  function paintJourneys(s) {
    const { stages, people } = s.data;
    const sel = people.filter((p) => s.kind === 'all' || p.kind === s.kind);
    const events = sel.flatMap((p) => p.events.map((e) => ({ ...e, p })));
    const slot = new Map(stages.map((x, i) => [x.id, `sl-${(i % 8) + 1}`]));
    const counts = stages.map((x) => ({ ...x, n: events.filter((e) => e.stage === x.id).length }));
    const max = Math.max(1, ...counts.map((c) => c.n));
    const dated = events.filter((e) => e.year);
    const controls = el('div', { class: 'viz-tools' }, kindChips(s, () => paintJourneys(s)));
    const bars = el('section', { class: 'jr-block', 'aria-labelledby': 'jr-stage-h' },
      el('h3', { class: 'route-title', id: 'jr-stage-h', text: t('jrStagesTitle') }),
      el('p', { class: 'jr-sub', text: t('jrStagesSub', formatNumber(events.length), formatNumber(sel.length)) }),
      el('table', { class: 'jr-bars' },
        el('caption', { class: 'sr-only', text: t('jrStagesTitle') }),
        el('tbody', {}, ...counts.map((c) => {
          const bar = el('span', { class: `jr-bar ${slot.get(c.id)}` });
          bar.style.width = `${(c.n / max) * 100}%`;
          return el('tr', {}, el('th', { scope: 'row', text: pk(c.label) }),
            el('td', { class: 'jr-bar-cell' }, bar), el('td', { class: 'tnum jr-n', text: formatNumber(c.n) }));
        }))));
    const detail = el('div', { class: 'dbt-detail jr-detail', hidden: true, 'aria-live': 'polite' });
    const showPerson = (p, focusEv) => {
      detail.hidden = false;
      const evs = p.events.slice().sort((a, b) => (a.year || 9999) - (b.year || 9999));
      detail.replaceChildren(
        el('p', { class: 'dbt-who' }, el('a', { href: deps.personaHref(p.id), 'data-nav': true, text: pk(p.name) }),
          el('span', { class: 'dbt-co', text: [pk(p.company), kindLabel(p.kind)].filter(Boolean).join(' · ') })),
        el('ol', { class: 'jr-steps', role: 'list' }, ...evs.map((e) => el('li', { class: e === focusEv ? 'is-on' : null },
          el('span', { class: `jr-stage ${slot.get(e.stage)}` }, el('span', { class: 'jr-chip', 'aria-hidden': 'true' }), el('span', { text: pk((stages.find((x) => x.id === e.stage) || {}).label) })),
          el('span', { class: 'jr-year tnum', text: e.year ? String(e.year) : t('jrNoYear') }),
          el('span', { class: 'jr-story', text: pk(e.text) }), playBtn(e)))),
        personLinks(p, null));
      player.defineQueue(QUEUE, evs.map(momentOf));
    };
    const blocks = [controls, bars];
    if (dated.length) blocks.push(yearPlot(s, stages, dated, slot, showPerson));
    blocks.push(detail);
    // People with the most stories: a quick way in.
    const top = sel.slice().sort((a, b) => b.events.length - a.events.length || (b.events.filter((e) => e.year).length - a.events.filter((e) => e.year).length)).slice(0, 18);
    blocks.push(el('section', { class: 'jr-block', 'aria-labelledby': 'jr-people-h' },
      el('h3', { class: 'route-title', id: 'jr-people-h', text: t('jrPeopleTitle') }),
      el('ul', { class: 'jr-people', role: 'list' }, ...top.map((p) => el('li', {},
        el('button', { type: 'button', class: 'chip', onclick: () => { showPerson(p, null); detail.scrollIntoView({ behavior: scrollBehavior(), block: 'nearest' }); } },
          el('span', { class: `viz-dot k-${p.kind}`, 'aria-hidden': 'true' }), el('span', { text: pk(p.name) }), el('span', { class: 'tnum jr-n', text: String(p.events.length) })))))));
    s.body.replaceChildren(...blocks);
    player.defineQueue(QUEUE, events.map(momentOf));
  }

  function yearPlot(s, stages, dated, slot, showPerson) {
    const years = dated.map((e) => e.year);
    const y0 = Math.min(...years), y1 = Math.max(...years);
    const W = 900, rowH = 30, pad = { l: 120, r: 24, t: 10, b: 28 };
    const H = pad.t + rowH * stages.length + pad.b;
    const x = (y) => pad.l + ((y - y0 + 0.5) / (y1 - y0 + 1)) * (W - pad.l - pad.r);
    const root = svg('svg', { class: 'jr-plot', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('jrYearsAria', dated.length, y0, y1) });
    const grid = svg('g', { class: 'viz-grid' });
    const step = y1 - y0 > 20 ? 5 : y1 - y0 > 8 ? 2 : 1;
    for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) {
      grid.append(svg('line', { x1: x(y), x2: x(y), y1: pad.t, y2: H - pad.b }), svg('text', { x: x(y), y: H - 8, 'text-anchor': 'middle' }, document.createTextNode(String(y))));
    }
    root.append(grid);
    stages.forEach((st, i) => {
      root.append(svg('text', { class: 'jr-row-label', x: pad.l - 22, y: pad.t + rowH * i + rowH / 2 + 4, 'text-anchor': 'end' }, document.createTextNode(pk(st.label))));
    });
    // Same year and stage: stack a little so every story stays visible.
    const stack = new Map();
    const tip = el('div', { class: 'viz-tip', hidden: true });
    for (const e of dated) {
      const i = stages.findIndex((x2) => x2.id === e.stage);
      const k = `${e.year}|${i}`;
      const n = stack.get(k) || 0;
      stack.set(k, n + 1);
      const cx = x(e.year) + ((n % 5) - 2) * 4.5, cy = pad.t + rowH * i + rowH / 2 + (Math.floor(n / 5) % 3 - 1) * 6;
      const dot = svg('circle', { class: `jr-dot ${slot.get(e.stage)}`, cx, cy, r: 4.5 });
      dot.addEventListener('pointerenter', (ev) => {
        tip.hidden = false;
        tip.replaceChildren(el('p', { class: 'viz-tip-h', text: `${e.year} · ${pk(e.p.name)}` }), el('p', { text: pk(e.text) }));
        const r = root.getBoundingClientRect();
        tip.style.left = `${ev.clientX - r.left + 12}px`;
        tip.style.top = `${ev.clientY - r.top + 12}px`;
      });
      dot.addEventListener('pointerleave', () => { tip.hidden = true; });
      dot.addEventListener('click', () => { tip.hidden = true; showPerson(e.p, e); });
      root.append(dot);
    }
    return el('section', { class: 'jr-block', 'aria-labelledby': 'jr-year-h' },
      el('h3', { class: 'route-title', id: 'jr-year-h', text: t('jrYearsTitle') }),
      el('p', { class: 'jr-sub', text: t('jrYearsSub', formatNumber(dated.length)) }),
      el('div', { class: 'jr-plot-wrap' }, root, tip));
  }

  // ================================================================== NETWORK
  const GRAPH_MAX = 45;
  function paintNetwork(s) {
    const { orgs, people, links } = s.data;
    const controls = el('div', { class: 'viz-tools' }, kindChips(s, () => paintNetwork(s)),
      el('button', { type: 'button', class: 'pill pill-quiet viz-toggle', onclick: () => { s.list = !s.list; paintNetwork(s); } },
        icon(s.list ? 'map' : 'grid'), el('span', { text: t(s.list ? 'netShowGraph' : 'netShowList') })));
    const pById = new Map(people.map((p) => [p.id, p]));
    const live = links.filter((l) => s.kind === 'all' || (pById.get(l.person) || {}).kind === s.kind);
    const byOrg = new Map(orgs.map((o) => [o.id, []]));
    for (const l of live) byOrg.get(l.org).push(l);
    const shown = orgs.filter((o) => byOrg.get(o.id).length >= 2);
    const detail = el('div', { class: 'dbt-detail net-detail', hidden: true, 'aria-live': 'polite' });
    const relText = (rel) => rel.map((r) => t(`rel_${r}`)).join(' · ');
    const showOrg = (o) => {
      detail.hidden = false;
      const ls = byOrg.get(o.id);
      detail.replaceChildren(
        el('p', { class: 'dbt-who' }, el('strong', { text: pk(o.name) || o.name.en || o.name.ko }), el('span', { class: 'dbt-co', text: t('netPeopleN', ls.length) })),
        el('ul', { class: 'net-people', role: 'list' }, ...ls.map((l) => {
          const p = pById.get(l.person);
          return el('li', {}, el('span', { class: `viz-dot k-${p.kind}`, 'aria-hidden': 'true' }),
            el('a', { href: deps.personaHref(p.id), 'data-nav': true, text: pk(p.name) }),
            el('span', { class: 'dbt-co', text: [pk(p.company), relText(l.rel)].filter(Boolean).join(' · ') }));
        })));
      if (s.graph) s.graph.focus(o.id);
    };
    const showPerson = (p) => {
      detail.hidden = false;
      const mine = live.filter((l) => l.person === p.id);
      detail.replaceChildren(
        el('p', { class: 'dbt-who' }, el('a', { href: deps.personaHref(p.id), 'data-nav': true, text: pk(p.name) }),
          el('span', { class: 'dbt-co', text: [pk(p.company), kindLabel(p.kind)].filter(Boolean).join(' · ') })),
        el('ul', { class: 'net-people', role: 'list' }, ...mine.map((l) => {
          const o = orgs.find((x) => x.id === l.org);
          return el('li', {}, el('button', { type: 'button', class: 'text-link', onclick: () => showOrg(o) }, el('span', { text: pk(o.name) || o.name.en })),
            el('span', { class: 'dbt-co', text: relText(l.rel) }));
        })),
        personLinks(p, null));
      if (s.graph) s.graph.focus(p.id);
    };
    const sub = el('p', { class: 'jr-sub', text: t('netSub', shown.length, new Set(live.filter((l) => shown.some((o) => o.id === l.org)).map((l) => l.person)).size) });
    if (s.list || !shown.length) {
      s.graph = null;
      s.body.replaceChildren(controls, sub, el('ol', { class: 'net-list', role: 'list' }, ...shown.map((o) => el('li', {},
        el('button', { type: 'button', class: 'net-org-btn', onclick: () => showOrg(o) },
          el('strong', { text: pk(o.name) || o.name.en }), el('span', { class: 'tnum dbt-co', text: t('netPeopleN', byOrg.get(o.id).length) })),
        el('span', { class: 'net-faces' }, ...byOrg.get(o.id).slice(0, 8).map((l) => el('span', { class: 'net-face', text: pk((pById.get(l.person) || {}).name) })))))), detail);
      return;
    }
    const top = shown.slice().sort((a, b) => byOrg.get(b.id).length - byOrg.get(a.id).length).slice(0, GRAPH_MAX);
    s.graph = graph(top, byOrg, pById, showOrg, showPerson);
    const more = shown.length > top.length ? el('p', { class: 'jr-sub', text: t('netTop', top.length, shown.length) }) : null;
    s.body.replaceChildren(controls, sub, more, s.graph.node, detail);
  }

  // A small force layout (people <-> companies), computed once per filter and drawn static.
  function graph(orgs, byOrg, pById, onOrg, onPerson) {
    const nodes = [], index = new Map();
    let seed = 7;
    const rand = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
    for (const o of orgs) { index.set(o.id, nodes.length); nodes.push({ id: o.id, org: o, x: rand() * 2 - 1, y: rand() * 2 - 1, r: 5 + Math.sqrt(byOrg.get(o.id).length) * 3.2 }); }
    const edges = [];
    for (const o of orgs) for (const l of byOrg.get(o.id)) {
      if (!index.has(l.person)) { index.set(l.person, nodes.length); nodes.push({ id: l.person, person: pById.get(l.person), x: rand() * 2 - 1, y: rand() * 2 - 1, r: 3.2 }); }
      edges.push([index.get(o.id), index.get(l.person)]);
    }
    const n = nodes.length;
    for (let it = 0; it < 260; it += 1) {
      const a = 0.08 * (1 - it / 260) + 0.004;
      const fx = new Float64Array(n), fy = new Float64Array(n);
      for (let i = 0; i < n; i += 1) for (let j = i + 1; j < n; j += 1) {
        const dx = nodes[i].x - nodes[j].x, dy = nodes[i].y - nodes[j].y;
        const d2 = dx * dx + dy * dy + 1e-4;
        const f = 0.006 / d2;
        fx[i] += dx * f; fy[i] += dy * f; fx[j] -= dx * f; fy[j] -= dy * f;
      }
      for (const [i, j] of edges) {
        const dx = nodes[j].x - nodes[i].x, dy = nodes[j].y - nodes[i].y;
        const d = Math.sqrt(dx * dx + dy * dy) + 1e-6;
        const f = (d - 0.14) * 0.4;
        fx[i] += (dx / d) * f; fy[i] += (dy / d) * f; fx[j] -= (dx / d) * f; fy[j] -= (dy / d) * f;
      }
      for (let i = 0; i < n; i += 1) {
        fx[i] -= nodes[i].x * 0.02; fy[i] -= nodes[i].y * 0.02; // gravity
        nodes[i].x += Math.max(-0.05, Math.min(0.05, fx[i] * a));
        nodes[i].y += Math.max(-0.05, Math.min(0.05, fy[i] * a));
      }
    }
    const xs = nodes.map((d) => d.x), ys = nodes.map((d) => d.y);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const W = 960, H = Math.round(W * Math.min(0.9, Math.max(0.55, (maxY - minY) / Math.max(1e-6, maxX - minX)))), m = 40;
    const sx = (v) => m + ((v - minX) / Math.max(1e-6, maxX - minX)) * (W - 2 * m);
    const sy = (v) => m + ((v - minY) / Math.max(1e-6, maxY - minY)) * (H - 2 * m);
    const root = svg('svg', { class: 'net-svg', viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': t('netAria', orgs.length) });
    const gE = svg('g', { class: 'net-edges' }), gN = svg('g', {}), gL = svg('g', { class: 'net-labels', 'aria-hidden': 'true' });
    const lines = edges.map(([i, j]) => {
      const ln = svg('line', { x1: sx(nodes[i].x), y1: sy(nodes[i].y), x2: sx(nodes[j].x), y2: sy(nodes[j].y) });
      ln.dataset.a = nodes[i].id; ln.dataset.b = nodes[j].id;
      gE.append(ln);
      return ln;
    });
    const circles = new Map();
    for (const d of nodes) {
      const c = svg('circle', { cx: sx(d.x), cy: sy(d.y), r: d.r, class: d.org ? 'net-org' : `net-person k-${d.person.kind}` });
      c.append(svg('title', {}, document.createTextNode(d.org ? (pk(d.org.name) || d.org.name.en) : pk(d.person.name))));
      c.addEventListener('click', () => (d.org ? onOrg(d.org) : onPerson(d.person)));
      circles.set(d.id, c);
      gN.append(c);
    }
    // Labels for the biggest companies, skipping ones that would collide.
    const placed = [];
    for (const d of nodes.filter((x) => x.org).sort((a, b) => b.r - a.r).slice(0, 40)) {
      const label = pk(d.org.name) || d.org.name.en;
      const w = label.length * (/[가-힣]/.test(label) ? 12 : 7) + 6;
      const bx = sx(d.x) - w / 2, by = sy(d.y) - d.r - 18;
      if (placed.some((b) => bx < b.x + b.w && bx + w > b.x && by < b.y + 16 && by + 16 > b.y)) continue;
      placed.push({ x: bx, y: by, w });
      gL.append(svg('text', { x: sx(d.x), y: sy(d.y) - d.r - 5, 'text-anchor': 'middle' }, document.createTextNode(label)));
    }
    root.append(gE, gN, gL);
    const focus = (id) => {
      const near = new Set([id]);
      for (const ln of lines) {
        const on = ln.dataset.a === id || ln.dataset.b === id;
        ln.classList.toggle('is-on', on);
        if (on) { near.add(ln.dataset.a); near.add(ln.dataset.b); }
      }
      for (const [k, c] of circles) c.classList.toggle('is-dim', !near.has(k));
    };
    return { node: el('div', { class: 'net-wrap' }, root), focus };
  }

  return {
    view,
    leave() { st = null; },
    relabel(r) { view(r); },
  };
}
