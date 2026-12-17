// "둘러보기": the use-case catalog on the home page.
// Content comes from usecases.data.js (curated) or, in sample mode, from
// mock-usecases.data.js. Everything is validated here; a missing or broken
// file returns null and the home page simply goes without the catalog.

import { t, lang, formatNumber } from './i18n.js';
import { el, icon, announce } from './dom.js';

const MODES = new Set(['ask', 'search', 'videos']);
const str = (v, n) => (typeof v === 'string' ? v.trim().slice(0, n) : '');
const pair = (o, n) => (o && typeof o === 'object' ? { ko: str(o.ko, n), en: str(o.en, n) } : { ko: '', en: '' });
const YEAR = /^\d{4}(-\d{2}-\d{2})?$/;

export async function loadCatalog(path) {
  try {
    const mod = await import(path);
    return validate(mod);
  } catch {
    return null;
  }
}

function validate(mod) {
  const cats = (Array.isArray(mod.CATEGORIES) ? mod.CATEGORIES : [])
    .filter((c) => c && typeof c.id === 'string')
    .map((c) => ({ id: str(c.id, 40), emoji: str(c.emoji, 8), ko: str(c.ko, 30), en: str(c.en, 30) }))
    .filter((c) => c.ko || c.en);
  const cases = (Array.isArray(mod.USECASES) ? mod.USECASES : [])
    .filter((u) => u && typeof u.id === 'string' && MODES.has(u.mode))
    .map((u) => {
      const f = u.filters && typeof u.filters === 'object' ? u.filters : {};
      return {
        id: str(u.id, 60),
        categories: (Array.isArray(u.categories) ? u.categories : []).map((x) => str(x, 40)),
        emoji: str(u.emoji, 8),
        title: pair(u.title, 80),
        desc: pair(u.desc, 160),
        mode: u.mode,
        prompt: pair(u.prompt, 500),
        filters: {
          ch: ['ko', 'en'].includes(f.channel) ? f.channel : 'all',
          from: YEAR.test(String(f.from || '')) ? String(f.from).slice(0, 4) : '',
          to: YEAR.test(String(f.to || '')) ? String(f.to).slice(0, 4) : '',
        },
        stat: u.stat && typeof u.stat === 'object'
          ? { videos: Math.max(0, Math.floor(Number(u.stat.videos) || 0)), moments: Math.max(0, Math.floor(Number(u.stat.moments) || 0)) }
          : null,
      };
    })
    .filter((u) => (u.title.ko || u.title.en) && (u.mode === 'videos' || u.prompt.ko || u.prompt.en));
  const ids = new Set(cases.map((u) => u.id));
  const sections = (Array.isArray(mod.SECTIONS) ? mod.SECTIONS : [])
    .filter((s) => s && typeof s.id === 'string')
    .map((s) => ({ id: str(s.id, 40), ko: str(s.ko, 60), en: str(s.en, 60), items: (Array.isArray(s.items) ? s.items : []).filter((x) => ids.has(x)) }))
    .filter((s) => s.items.length && (s.ko || s.en));
  const examples = (Array.isArray(mod.EXAMPLES) ? mod.EXAMPLES : []).map((x) => pair(x, 200)).filter((x) => x.ko || x.en);
  if (!cases.length && !examples.length) return null;
  return { categories: cats, sections, cases, examples };
}

/** Text in the UI language, else the other one. */
export const pick = (o) => (o && (o[lang()] || o.ko || o.en)) || '';

/** The question a use case sends, in the UI language. */
export const promptOf = (u) => pick(u.prompt);

const SECTIONS_SHOWN = 3; // sections on 추천 before "모든 사례 보기"
const SHOW = 3; // cards per section before "more"

/**
 * @param {object} cat     validated catalog
 * @param {object} state   { cat: 'pick', open: Set<sectionId>, all: false } — kept by the caller across renders
 * @param {(u:object) => void} onStart
 */
export function exploreSection(cat, state, onStart) {
  if (!cat || !cat.cases.length) return null;
  const byId = new Map(cat.cases.map((u) => [u.id, u]));
  const sec = el('section', { class: 'explore', 'aria-labelledby': 'explore-h' },
    el('div', { class: 'section-head' }, el('h2', { id: 'explore-h', class: 'section-title', text: t('exploreTitle') })),
  );
  const body = el('div', { class: 'explore-body', id: 'uc-body' });
  const shownCount = () => body.querySelectorAll('.uc').length;
  // Categories are one choice out of several: radios (arrow keys move and
  // select), styled as chips like the library's channel filter.
  const chips = cat.categories.length > 1
    ? el('fieldset', { class: 'chips' },
      el('legend', { class: 'sr-only', text: t('exploreCats') }),
      ...cat.categories.map((c) => {
        const input = el('input', { type: 'radio', name: 'uc-cat', value: c.id, checked: c.id === state.cat ? true : null });
        input.addEventListener('change', () => {
          if (!input.checked || state.cat === c.id) return;
          state.cat = c.id;
          paint();
          announce(t('ucCatShown', pick(c), shownCount()));
        });
        return el('label', { class: 'chip-radio', 'data-cat': c.id }, input,
          el('span', {}, c.emoji ? el('span', { class: 'chip-emoji', 'aria-hidden': 'true', text: c.emoji }) : null, el('span', { text: pick(c) })));
      }))
    : null;
  if (chips) sec.append(chips);
  sec.append(body);

  const card = (u) => {
    const tid = `uc-${u.id}`;
    const meta = [];
    // 'videos' cards carry only stat.videos, and it is the library total for
    // their filters, so it reads "영상 N편" rather than "관련 영상".
    if (u.stat && u.stat.videos) meta.push(t(u.mode === 'videos' ? 'ucLibVideos' : 'ucVideos', formatNumber(u.stat.videos)));
    if (u.stat && u.stat.moments) meta.push(t('ucMoments', formatNumber(u.stat.moments)));
    const title = pick(u.title);
    return el('li', { class: 'uc' },
      el('span', { class: 'uc-emoji', 'aria-hidden': 'true', text: u.emoji || '•' }),
      el('div', { class: 'uc-body' },
        el('p', { class: 'uc-title', id: tid, text: title }),
        pick(u.desc) ? el('p', { class: 'uc-desc', text: pick(u.desc) }) : null,
        meta.length ? el('p', { class: 'uc-meta tnum', text: meta.join(' · ') }) : null,
      ),
      el('button', { type: 'button', class: 'pill uc-go', 'data-uc': u.id, onclick: () => onStart(u) },
        el('span', { text: t('ucStart') }), el('span', { class: 'sr-only', text: `: ${title}` })),
    );
  };

  // "모든 사례 보기" swaps the curated sections for every use case in one list.
  const allToggle = (expanded) => el('button', {
    type: 'button', class: 'more-link uc-all', 'aria-expanded': String(expanded), 'aria-controls': 'uc-body',
    onclick: () => {
      state.all = !state.all;
      paint();
      const again = body.querySelector('.uc-all');
      if (again) again.focus();
    },
  }, el('span', { text: expanded ? t('ucAllLess') : t('ucAll', cat.cases.length) }), icon('chev', expanded ? 'is-open' : ''));

  const group = (id, heading, items, collapsible, extra = null) => {
    const open = state.open.has(id) || !collapsible || items.length <= SHOW;
    const listId = `ucl-${id}`;
    const head = el('div', { class: 'uc-head' }, el('h3', { class: 'uc-h', text: heading }));
    if (extra) head.append(extra);
    if (collapsible && items.length > SHOW) {
      head.append(el('button', {
        type: 'button', class: 'more-link', 'aria-expanded': String(open), 'aria-controls': listId,
        onclick: () => {
          if (state.open.has(id)) state.open.delete(id); else state.open.add(id);
          const keep = document.activeElement;
          paint();
          const again = body.querySelector(`[aria-controls="${CSS.escape(listId)}"]`);
          if (keep && again) again.focus();
        },
      }, el('span', { text: open ? t('ucLess') : t('ucMore', items.length) }), icon('chev', open ? 'is-open' : '')));
    }
    return el('div', { class: 'uc-group' }, head,
      el('ul', { class: 'uc-list', id: listId, role: 'list' }, ...(open ? items : items.slice(0, SHOW)).map(card)));
  };

  function paint() {
    const groups = [];
    if (state.cat === (cat.categories[0] && cat.categories[0].id) || !cat.categories.length) {
      if (state.all || !cat.sections.length) {
        groups.push(group('all', t('ucAllTitle'), cat.cases, false, cat.sections.length ? allToggle(true) : null));
      } else {
        for (const s of cat.sections.slice(0, SECTIONS_SHOWN)) groups.push(group(s.id, pick(s), s.items.map((x) => byId.get(x)), true));
        groups.push(el('div', { class: 'uc-foot' }, allToggle(false)));
      }
    } else {
      const c = cat.categories.find((x) => x.id === state.cat);
      const items = cat.cases.filter((u) => u.categories.includes(state.cat));
      groups.push(group(`cat-${state.cat}`, c ? pick(c) : '', items, false));
    }
    body.replaceChildren(...groups);
  }
  paint();
  return sec;
}
