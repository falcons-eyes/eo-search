// Numbered pagination as real links (?…&p=N), so pages are shareable and
// back/forward work. Links carry data-nav; app.js routes them in place.
//
//   pager({ page, pages, hasNext, href, label })
//   - pages: total page count, or null when the server gives no total (v2):
//     then only prev / next and "page N" are shown.

import { t } from './i18n.js';
import { el, icon } from './dom.js';

/** 1 … 4 5 6 … 14 — at most 7 slots. */
export function windowed(page, pages) {
  if (pages <= 7) return Array.from({ length: pages }, (_, i) => i + 1);
  const out = [1];
  let a = Math.max(2, page - 1);
  let b = Math.min(pages - 1, page + 1);
  if (page <= 3) { a = 2; b = 5; }
  if (page >= pages - 2) { a = pages - 4; b = pages - 1; }
  if (a > 2) out.push(0);
  for (let i = a; i <= b; i += 1) out.push(i);
  if (b < pages - 1) out.push(0);
  out.push(pages);
  return out;
}

export function pager({ page, pages, hasNext, href, label }) {
  const known = Number.isFinite(pages) && pages > 0;
  if (known && pages <= 1) return null;
  if (!known && page <= 1 && !hasNext) return null;
  const nextOk = known ? page < pages : !!hasNext;
  const step = (dir) => {
    const target = page + dir;
    const ok = dir < 0 ? page > 1 : nextOk;
    const content = dir < 0
      ? [icon('prev'), el('span', { class: 'pg-word', text: t('pagePrev') })]
      : [el('span', { class: 'pg-word', text: t('pageNext') }), icon('next')];
    return ok
      ? el('a', { class: `pg-step pg-${dir < 0 ? 'prev' : 'next'}`, href: href(target), 'data-nav': true, rel: dir < 0 ? 'prev' : 'next' }, ...content)
      : el('span', { class: `pg-step pg-${dir < 0 ? 'prev' : 'next'} is-off`, 'aria-hidden': 'true' }, ...content);
  };
  const list = el('ul', { class: 'pg-list', role: 'list' });
  if (known) {
    for (const n of windowed(page, pages)) {
      if (!n) { list.append(el('li', { class: 'pg-gap', 'aria-hidden': 'true', text: '…' })); continue; }
      // Visible "3", spoken "3쪽" / "Page 3": the extra words are sr-only text,
      // so the accessible name still starts with what is on screen.
      const [pre = '', post = ''] = t('pageN', n).split(String(n));
      list.append(el('li', {}, el('a', {
        class: 'pg-num tnum', href: href(n), 'data-nav': true,
        'aria-current': n === page ? 'page' : null,
      },
      pre ? el('span', { class: 'sr-only', text: pre }) : null,
      String(n),
      post ? el('span', { class: 'sr-only', text: post }) : null)));
    }
  }
  const pos = el('p', { class: `pg-pos tnum${known ? ' is-narrow' : ''}` },
    el('span', { text: known ? t('pageOf', page, pages) : t('pageOnly', page) }));
  return el('nav', { class: 'pager', 'aria-label': label },
    step(-1), known ? list : null, pos, step(1));
}
