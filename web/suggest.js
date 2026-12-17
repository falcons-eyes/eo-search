// Search-box autocomplete (GET /api/suggest), ARIA 1.2 combobox + listbox.
// Disabled entirely when the server has no /api/suggest.

import { t } from './i18n.js';
import { el, announce } from './dom.js';

export function initSuggest({ input, list, fetcher, onPickVideo, onPickText, enabled }) {
  let items = [];
  let active = -1;
  let timer = 0;
  let ctrl = null;
  let failures = 0;
  let lastQ = '';
  let suppressed = false; // set by close(); cleared by the next keystroke

  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-expanded', 'false');
  input.setAttribute('aria-controls', list.id);

  const typeLabel = (type) => ({
    name: t('suggestName'), video: t('suggestVideo'), person: t('suggestPerson'), company: t('suggestCompany'),
  }[type] || t('suggestOther'));

  /** Close the list and cancel anything pending, so a late reply cannot reopen it. */
  function close() {
    clearTimeout(timer);
    if (ctrl) { ctrl.abort(); ctrl = null; }
    suppressed = true;
    lastQ = '';
    items = [];
    active = -1;
    list.hidden = true;
    list.replaceChildren();
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }

  function setActive(i) {
    active = i;
    const opts = list.querySelectorAll('[role="option"]');
    opts.forEach((o, j) => o.setAttribute('aria-selected', String(j === i)));
    if (i >= 0 && opts[i]) {
      input.setAttribute('aria-activedescendant', opts[i].id);
      opts[i].scrollIntoView({ block: 'nearest' });
    } else {
      input.removeAttribute('aria-activedescendant');
    }
  }

  function pick(i) {
    const s = items[i];
    close();
    if (!s) return;
    if (s.video_id) onPickVideo(s);
    else onPickText(s.text);
  }

  function render() {
    if (!items.length) { close(); return; }
    list.replaceChildren(...items.map((s, i) => el('li', {
      id: `sg-${i}`,
      role: 'option',
      class: `sg-item sg-${s.type || 'other'}`,
      'aria-selected': 'false',
      onmousedown: (e) => e.preventDefault(), // keep focus in the input
      onclick: () => pick(i),
    },
    el('span', { class: 'sg-type', text: typeLabel(s.type) }),
    el('span', { class: 'sg-text', text: s.text }),
    s.videos ? el('span', { class: 'sg-count tnum', text: t('suggestVideos', s.videos) }) : null,
    )));
    list.hidden = false;
    input.setAttribute('aria-expanded', 'true');
    active = -1;
    announce(t('suggestCount', items.length));
  }

  async function load(q) {
    if (ctrl) ctrl.abort();
    ctrl = new AbortController();
    const { signal } = ctrl;
    try {
      const body = await fetcher(q, signal);
      if (signal.aborted || suppressed || input.value.trim() !== q) return;
      failures = 0;
      const raw = Array.isArray(body && body.suggestions) ? body.suggestions : [];
      items = raw
        .filter((s) => s && typeof s.text === 'string' && s.text.trim())
        .slice(0, 8)
        .map((s) => ({
          type: String(s.type || ''),
          text: s.text.slice(0, 200),
          video_id: s.type !== 'name' && typeof s.video_id === 'string' ? s.video_id.slice(0, 32) : '',
          videos: s.type === 'name' && Number.isFinite(Number(s.videos)) ? Math.max(0, Math.floor(Number(s.videos))) : 0,
        }));
      if (document.activeElement === input) render();
    } catch (err) {
      if (err && err.name === 'AbortError') return;
      failures += 1;
      close();
    }
  }

  input.addEventListener('input', () => {
    clearTimeout(timer);
    suppressed = false;
    const q = input.value.trim();
    if (!enabled() || failures >= 2 || !q || q.length > 50) { close(); return; }
    if (q === lastQ && items.length) return;
    lastQ = q;
    timer = setTimeout(() => load(q), 140);
  });

  input.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (list.hidden) {
      if (e.key === 'ArrowDown' && items.length) { render(); setActive(0); e.preventDefault(); }
      else if (e.key === 'Escape') close(); // also cancels a lookup that has not opened yet
      return;
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); setActive(active + 1 >= items.length ? 0 : active + 1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active <= 0 ? items.length - 1 : active - 1); }
    else if (e.key === 'Enter' && active >= 0) { e.preventDefault(); e.stopPropagation(); pick(active); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); }
    else if (e.key === 'Tab') close();
  });

  input.addEventListener('blur', () => setTimeout(close, 120));

  return { close, isOpen: () => !list.hidden };
}
