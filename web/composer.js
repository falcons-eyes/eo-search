// The chat composer: an auto-growing textarea docked under the conversation.
// Enter sends, Shift+Enter adds a line, and Enter that commits an IME
// composition (Korean, Japanese, …) never sends. While an answer streams the
// send button turns into Stop (the same element, so focus stays on it).

import { t } from './i18n.js';
import { el, icon } from './dom.js';

const MAX = 500;

export function createComposer({ id, onSend, onStop }) {
  let busy = false;
  let composing = false;
  let lastCompositionEnd = 0;

  const ta = el('textarea', {
    id, class: 'cmp-input', rows: '1', maxlength: String(MAX), autocomplete: 'off',
    enterkeyhint: 'send', 'aria-describedby': `${id}-hint`,
  });
  const label = el('label', { class: 'sr-only', for: id });
  const btnText = el('span', { class: 'sr-only' });
  const btnIcon = el('span', { class: 'cmp-btn-icon', 'aria-hidden': 'true' });
  const btn = el('button', { type: 'submit', class: 'cmp-btn' }, btnIcon, btnText);
  const count = el('span', { class: 'cmp-count tnum', 'aria-hidden': 'true' });
  const chips = el('p', { class: 'cmp-chips' });
  const hint = el('p', { class: 'cmp-hint', id: `${id}-hint` });
  const form = el('form', { class: 'cmp', novalidate: true },
    label,
    el('div', { class: 'cmp-box' }, ta, count, btn),
  );
  const root = el('div', { class: 'cmp-dock' }, chips, form, hint);

  const grow = () => {
    ta.style.height = 'auto'; // CSSOM: allowed under style-src 'self'
    const max = Math.round(parseFloat(getComputedStyle(ta).lineHeight || '24') * 7);
    ta.style.height = `${Math.min(ta.scrollHeight, max)}px`;
    ta.classList.toggle('is-scrolling', ta.scrollHeight > max);
    const n = ta.value.length;
    count.textContent = n >= MAX - 100 ? `${n}/${MAX}` : '';
  };

  const paint = () => {
    btn.classList.toggle('is-stop', busy);
    btn.type = busy ? 'button' : 'submit';
    btnText.textContent = busy ? t('stopAnswer') : t('send');
    btnIcon.replaceChildren(icon(busy ? 'stop' : 'send'));
    btn.setAttribute('aria-keyshortcuts', busy ? 'Escape' : 'Enter');
  };

  const send = () => {
    if (busy) return;
    const q = ta.value.trim().slice(0, MAX);
    if (!q) { ta.focus(); return; }
    if (onSend(q) !== false) {
      ta.value = '';
      grow();
    }
  };

  form.addEventListener('submit', (e) => { e.preventDefault(); send(); });
  btn.addEventListener('click', (e) => {
    if (!busy) return;
    e.preventDefault();
    onStop();
  });
  // The Stop button advertises Escape: honour it there too, before the
  // page-level Esc (close the player) sees it.
  btn.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !busy) return;
    e.preventDefault();
    e.stopPropagation();
    onStop();
  });
  ta.addEventListener('input', grow);
  ta.addEventListener('compositionstart', () => { composing = true; });
  ta.addEventListener('compositionend', () => { composing = false; lastCompositionEnd = performance.now(); });
  ta.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && busy) { e.preventDefault(); onStop(); return; }
    if (e.key !== 'Enter' || e.shiftKey || e.altKey || e.metaKey || e.ctrlKey) return;
    // IME: Chrome reports isComposing; Safari fires compositionend *before*
    // the Enter keydown (keyCode 229). Either way that Enter is the IME's.
    if (e.isComposing || composing || e.keyCode === 229 || performance.now() - lastCompositionEnd < 30) return;
    e.preventDefault();
    send();
  });

  const api = {
    root,
    textarea: ta,
    setBusy(v) { busy = !!v; paint(); },
    setLabel(text, placeholder) { label.textContent = text; ta.placeholder = placeholder; },
    setHint(text) { hint.textContent = text; },
    setChips(nodes) { chips.replaceChildren(...nodes); chips.hidden = !nodes.length; },
    fill(text) { ta.value = text.slice(0, MAX); grow(); ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); },
    focus() { ta.focus({ preventScroll: true }); },
    relabel() { paint(); },
  };
  paint();
  chips.hidden = true;
  return api;
}
