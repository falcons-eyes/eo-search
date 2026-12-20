// v5 "창업자 비교": two to four people side by side, row by row (what they say, the stories
// they tell, words they used, how they speak). Every row is the AI-made profile the "CEO와
// 대화" pages already show, and every belief, story and quote carries a button that plays
// the scene it came from, so a reader can check it. A real <table>: columns are people,
// row headers say what is compared; it scrolls sideways on a phone with the first column pinned.
import { el, icon, announce, clock, langOf } from './dom.js';
import { t, formatNumber } from './i18n.js';
import { ApiError } from './api.js';
import * as player from './player.js';
import {
  PID_RE, sanitizeCard, sanitizeDetail, nameOf, companyRole, eraText, avatar, aiTag, pk, momentAt, profileQueue,
} from './personas.js';
import { vizHead } from './insights.js';

export const MAX_CMP = 4;
const QUEUE = 'compare';

/** Parse ?ids= into at most MAX_CMP well-formed persona ids. */
export const parseIds = (s) => [...new Set(String(s || '').split(',').map((x) => x.trim()).filter((x) => PID_RE.test(x)))].slice(0, MAX_CMP);

/**
 * deps: { backend, content, newController, releaseController, notice, personaHref(id), setUrl(patch) }
 */
export function createCompare(deps) {
  const { backend, content } = deps;
  const details = new Map(); // id -> detail (or null when it failed)
  let st = null;

  function view(r) {
    document.title = `${t('vizCompare')} · ${t('brand')}`;
    const s = { ids: parseIds(r.ids), suggest: null, options: [], gone: [] };
    st = s;
    s.wrap = el('section', { class: 'viz viz-compare', 'aria-labelledby': 'viz-h' }, vizHead('compare'));
    s.picker = el('div', { class: 'cmp-picker' });
    s.body = el('div', { class: 'viz-body' });
    s.wrap.append(
      el('p', { class: 'p-note' }, icon('info'), el('span', { text: t('compareNote') })),
      s.picker, s.body);
    content.replaceChildren(s.wrap);
    paintPicker(s);
    load(s);
    if (!s.ids.length) loadSuggestions(s);
  }

  function setIds(s, ids, { focusTable = false } = {}) {
    s.ids = parseIds(ids.join(','));
    deps.setUrl({ ids: s.ids.join(',') });
    paintPicker(s);
    load(s, { focusTable });
    if (!s.ids.length && !s.suggest) loadSuggestions(s);
  }

  // ------------------------------------------------------------------ picker
  function paintPicker(s) {
    const full = s.ids.length >= MAX_CMP;
    const listId = 'cmp-options';
    const input = el('input', {
      type: 'search', class: 'cmp-input', id: 'cmp-q', list: listId, autocomplete: 'off', maxlength: '60',
      placeholder: t(full ? 'compareFull' : 'comparePlaceholder'), 'aria-describedby': 'cmp-hint', disabled: full ? true : null,
    });
    const dl = el('datalist', { id: listId });
    let timer = 0;
    input.addEventListener('input', () => {
      clearTimeout(timer);
      const q = input.value.trim();
      if (q.length < 1 || s.options.some((o) => o.label === q)) return;
      timer = setTimeout(() => searchPeople(s, q, dl), 220);
    });
    const form = el('form', { class: 'cmp-form', role: 'search', 'aria-label': t('compareAdd') },
      el('label', { class: 'sr-only', for: 'cmp-q', text: t('compareAdd') }),
      el('span', { class: 'cmp-search-icon', 'aria-hidden': 'true' }, icon('search')),
      input, dl,
      el('button', { type: 'submit', class: 'btn btn-quiet btn-sm', disabled: full ? true : null }, icon('plus'), el('span', { text: t('compareAddBtn') })));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      let hit = s.options.find((o) => o.label === q);
      if (!hit) { await searchPeople(s, q, dl); hit = s.options[0]; }
      if (!hit) { announce(t('compareNone', q)); input.setCustomValidity(t('compareNone', q)); input.reportValidity(); input.setCustomValidity(''); return; }
      if (s.ids.includes(hit.id)) { announce(t('compareAlready', hit.name)); input.value = ''; return; }
      input.value = '';
      setIds(s, [...s.ids, hit.id]);
      announce(t('compareAdded', hit.name));
      const again = document.getElementById('cmp-q');
      if (again && !again.disabled) again.focus();
    });
    const hint = el('p', { class: 'cmp-hint', id: 'cmp-hint', text: t('compareHint', s.ids.length, MAX_CMP) });
    const kids = [form, hint];
    if (!s.ids.length && s.suggest && s.suggest.length) {
      kids.push(el('div', { class: 'cmp-suggest' },
        el('p', { class: 'cmp-suggest-h', text: t('compareSuggest') }),
        el('ul', { class: 'cmp-suggest-list', role: 'list' }, ...s.suggest.map((set) => el('li', {},
          el('button', { type: 'button', class: 'chip', onclick: () => setIds(s, set.map((p) => p.id), { focusTable: true }) },
            el('span', { text: set.map((p) => nameOf(p)).join(' · ') })))))));
    }
    s.picker.replaceChildren(...kids);
  }

  async function searchPeople(s, q, dl) {
    const ctrl = deps.newController();
    try {
      const body = await backend.personas({ q, limit: 8 }, ctrl.signal);
      const cards = (Array.isArray(body && body.personas) ? body.personas : []).map(sanitizeCard).filter(Boolean);
      s.options = cards.map((p) => ({ id: p.id, name: nameOf(p), label: [nameOf(p), pk(p.company)].filter(Boolean).join(' · ') }));
      dl.replaceChildren(...s.options.map((o) => el('option', { value: o.label })));
    } catch (err) {
      if (!(err && err.name === 'AbortError')) s.options = [];
    } finally {
      deps.releaseController(ctrl);
    }
  }

  // A few ready-made comparisons from the most-interviewed people: two founders, two investors, a mix.
  async function loadSuggestions(s) {
    const ctrl = deps.newController();
    try {
      const body = await backend.personas({ sort: 'featured', limit: 24 }, ctrl.signal);
      const cards = (Array.isArray(body && body.personas) ? body.personas : []).map(sanitizeCard).filter(Boolean);
      const of = (k) => cards.filter((p) => p.kind === k);
      const f = of('founder'), i = of('investor'), c = of('ceo');
      const sets = [f.slice(0, 2), i.slice(0, 2), [f[2], c[0] || f[3], i[2] || i[0]].filter(Boolean), f.slice(3, 5)]
        .filter((x) => x.length >= 2);
      if (st !== s) return;
      s.suggest = sets.slice(0, 4);
      if (!s.ids.length) paintPicker(s);
    } catch { /* suggestions are optional */ } finally {
      deps.releaseController(ctrl);
    }
  }

  // ------------------------------------------------------------------ data
  async function load(s, { focusTable = false } = {}) {
    const want = s.ids.filter((id) => !details.has(id));
    if (!s.ids.length) { paintEmpty(s); return; }
    if (want.length) {
      s.body.replaceChildren(el('div', { class: 'viz-loading', role: 'status' }, el('span', { class: 'spinner', 'aria-hidden': 'true' }), el('span', { text: t('vizLoading') })));
      const ctrl = deps.newController();
      try {
        await Promise.all(want.map(async (id) => {
          try {
            details.set(id, sanitizeDetail(await backend.persona(id, ctrl.signal)));
          } catch (err) {
            if (err && err.name === 'AbortError') throw err;
            if (err instanceof ApiError && err.kind === 'not_found') details.set(id, null);
            else throw err;
          }
        }));
      } catch (err) {
        if (err && err.name === 'AbortError') return;
        if (st !== s) return;
        s.body.replaceChildren(deps.notice(err instanceof ApiError ? err : new ApiError('network'), { onRetry: () => load(s) }));
        return;
      } finally {
        deps.releaseController(ctrl);
      }
    }
    if (st !== s) return;
    paintTable(s);
    if (focusTable) { const cap = s.body.querySelector('.cmp-caption'); if (cap) { cap.setAttribute('tabindex', '-1'); cap.focus(); } }
  }

  function paintEmpty(s) {
    s.body.replaceChildren(el('div', { class: 'cmp-empty' },
      el('p', { class: 'cmp-empty-title', text: t('compareEmpty') }),
      el('p', { class: 'cmp-empty-body', text: t('compareEmptyBody') })));
    player.defineQueue(QUEUE, []);
  }

  // ------------------------------------------------------------------ table
  function playBtn(p, x) {
    const m = momentAt(p, x);
    if (!m) return null;
    return el('button', { type: 'button', class: 'pf-play', 'data-play-key': m.chunk_id, 'data-queue': QUEUE },
      icon('play'), el('span', { class: 'tnum', text: clock(m.start) }),
      el('span', { class: 'sr-only', lang: langOf(m.channel), text: ` ${t('playFrom', clock(m.start))}: ${m.title}` }));
  }

  function paintTable(s) {
    const people = s.ids.map((id) => details.get(id)).filter(Boolean);
    const gone = s.ids.filter((id) => details.get(id) === null);
    if (gone.length) {
      s.ids = s.ids.filter((id) => !gone.includes(id));
      deps.setUrl({ ids: s.ids.join(',') });
      paintPicker(s);
    }
    if (!people.length) { paintEmpty(s); return; }
    const remove = (p) => {
      setIds(s, s.ids.filter((x) => x !== p.id));
      announce(t('compareRemoved', nameOf(p)));
      const next = document.querySelector('.cmp-remove') || document.getElementById('cmp-q');
      if (next) next.focus();
    };
    const colHead = (p) => el('th', { scope: 'col', class: `cmp-person kind-${p.kind}` },
      el('div', { class: 'cmp-id' }, avatar(p, 'md'),
        el('div', { class: 'cmp-id-text' },
          el('a', { class: 'cmp-name', href: deps.personaHref(p.id), 'data-nav': true, text: nameOf(p) }),
          companyRole(p) ? el('span', { class: 'cmp-role', text: companyRole(p) }) : null)),
      el('button', { type: 'button', class: 'cmp-remove', 'aria-label': t('compareRemove', nameOf(p)), onclick: () => remove(p) }, icon('close')));
    const cell = (...kids) => el('td', {}, ...kids.flat().filter(Boolean));
    const row = (key, fn) => el('tr', {}, el('th', { scope: 'row', class: 'cmp-rowh', text: t(key) }), ...people.map((p) => cell(fn(p))));
    const list = (items) => (items.length ? el('ul', { class: 'cmp-list', role: 'list' }, ...items.map((x) => el('li', {}, ...x))) : el('span', { class: 'cmp-none', text: '—' }));
    const quoteLang = (p) => (p.lang === 'en' ? 'en' : 'ko');

    const rows = [
      row('compareTagline', (p) => el('p', { class: 'cmp-tagline', text: pk(p.tagline) || '—' })),
      row('profileTopics', (p) => (p.topics.length ? el('ul', { class: 'pcard-topics', role: 'list' }, ...p.topics.slice(0, 4).map((x) => el('li', { class: 'topic', text: pk(x) }))) : '—')),
      row('compareBeliefs', (p) => list(p.beliefs.slice(0, 3).map((b) => [el('span', { text: pk(b.text) }), ' ', playBtn(p, b)]))),
      row('compareStories', (p) => list(p.stories.slice(0, 2).map((x) => [el('strong', { class: 'cmp-story', text: pk(x.title) }), ' ', playBtn(p, x)]))),
      row('compareQuotes', (p) => list(p.quotes.slice(0, 2).map((q) => [el('q', { lang: quoteLang(p), text: q.text }), ' ', playBtn(p, q)]))),
      row('compareStyle', (p) => el('p', { text: pk(p.style.summary) || '—' })),
      row('compareEra', (p) => el('p', { class: 'tnum', text: [eraText(p), p.n_videos ? t('ceoVideos', formatNumber(p.n_videos)) : ''].filter(Boolean).join(' · ') })),
      el('tr', { class: 'cmp-actions' }, el('th', { scope: 'row', class: 'cmp-rowh', text: t('compareTalk') }),
        ...people.map((p) => cell(el('a', { class: 'btn btn-line btn-sm', href: deps.personaHref(p.id), 'data-nav': true },
          icon('chat'), el('span', { text: t('compareTalkTo', nameOf(p)) }))))),
    ];
    const table = el('table', { class: `cmp-table cols-${people.length}` },
      el('caption', { class: 'cmp-caption' }, el('span', { text: t('compareCaption', people.map(nameOf).join(', ')) }), ' ', aiTag()),
      el('thead', {}, el('tr', {}, el('td', { class: 'cmp-corner' }), ...people.map(colHead))),
      el('tbody', {}, ...rows));
    s.body.replaceChildren(el('div', { class: 'cmp-scroll', tabindex: '0', role: 'region', 'aria-label': t('compareScroll') }, table));
    player.defineQueue(QUEUE, people.flatMap((p) => profileQueue(p)));
  }

  return {
    view,
    leave() { st = null; },
    relabel(r) { view(r); },
  };
}
