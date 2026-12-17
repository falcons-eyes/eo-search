// The docked player ("rail"). One player for the whole app: it stays put while
// the answer scrolls, and steps through the current list of moments.
//
// Views describe playable moments as named queues; any element with
// data-play-key (+ data-queue) plays on click via document-level delegation.

import { t, lang } from './i18n.js';
import {
  $$, el, icon, clock, range, embedUrl, watchUrl, YT_ID, momentKey, disc, lineBadge, metaLine, thumb,
  dateText, announce, scrollBehavior, langOf,
} from './dom.js';

const queues = new Map(); // name -> item[]
const cur = { queue: '', index: -1, item: null, playing: false };
let rail;
let screen;
let np;
let transport;
let isMock = false;
let lastTrigger = null;
let mode = 'hidden'; // hidden | cued | playing
let screenKey = '';
let npKey = '';
// Transport controls are created once and only updated, so keyboard focus on
// them survives every refresh.
const tb = {};

export function initPlayer(root, { mock }) {
  rail = root;
  isMock = mock;
  screen = el('div', { class: 'screen' });
  np = el('div', { class: 'np' });
  transport = el('div', { class: 'transport' });
  rail.replaceChildren(
    el('h2', { class: 'sr-only', id: 'rail-h', text: t('nowPlaying') }),
    el('div', { class: 'player' }, screen, np, transport),
  );
  rail.setAttribute('aria-labelledby', 'rail-h');
  rail.setAttribute('tabindex', '-1'); // target of the "skip to player" link

  tb.prev = el('button', { type: 'button', class: 'tbtn', 'aria-keyshortcuts': 'K', onclick: () => {
    if (tb.prev.getAttribute('aria-disabled') !== 'true') step(-1);
  } }, icon('prev'), el('span', { class: 'tbtn-label' }));
  tb.pos = el('span', { class: 'tpos tnum' });
  tb.next = el('button', { type: 'button', class: 'tbtn', 'aria-keyshortcuts': 'J', onclick: () => {
    if (tb.next.getAttribute('aria-disabled') === 'true') return;
    if (cur.playing) step(1);
    else start(cur.queue, Math.max(0, cur.index));
  } }, el('span', { class: 'tbtn-label' }), icon('next'));
  tb.close = el('button', { type: 'button', class: 'tbtn tbtn-close', onclick: closePlayer }, icon('close'));
  transport.append(tb.prev, tb.pos, tb.next, tb.close);

  // Expose the docked player's height so focused content can scroll clear of it.
  if ('ResizeObserver' in window) {
    new ResizeObserver(() => {
      document.documentElement.style.setProperty('--rail-h', `${Math.round(rail.offsetHeight)}px`); // CSSOM
    }).observe(rail);
  }

  document.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-play-key]');
    if (!trigger || trigger.closest('.rail')) return;
    if (trigger.tagName === 'A') e.preventDefault();
    lastTrigger = trigger;
    play(trigger.dataset.playKey, trigger.dataset.queue || '');
  });
  sync();
}

const normalise = (name) => (m) => ({ ...m, key: momentKey(m), n: name.startsWith('turn-') ? m.n : 0 });

/** Replace (or create) a named queue. */
export function defineQueue(name, items) {
  queues.set(name, items.map(normalise(name)));
  if (cur.queue === name && cur.item) cur.index = queues.get(name).findIndex((x) => x.key === cur.item.key);
  sync();
}
export function appendQueue(name, items) {
  const list = queues.get(name) || [];
  const keys = new Set(list.map((x) => x.key));
  for (const it of items.map(normalise(name))) if (!keys.has(it.key)) { list.push(it); keys.add(it.key); }
  queues.set(name, list);
  sync();
}
/** Show this queue's first moment as a poster (no autoplay). */
export function cue(name) {
  if (cur.playing) { sync(); return; }
  const list = queues.get(name) || [];
  if (!list.length) { cur.item = null; cur.queue = ''; cur.index = -1; sync(); return; }
  cur.queue = name;
  cur.index = 0;
  cur.item = list[0];
  sync();
}
export function clearQueues() {
  queues.clear();
  if (!cur.playing) { cur.item = null; cur.queue = ''; cur.index = -1; }
  sync();
}
export function stop() {
  cur.playing = false;
  cur.item = null;
  cur.queue = '';
  cur.index = -1;
  sync();
}

function find(key, name) {
  if (name && queues.has(name)) {
    const i = queues.get(name).findIndex((x) => x.key === key);
    if (i >= 0) return { name, i };
  }
  for (const [qn, list] of queues) {
    const i = list.findIndex((x) => x.key === key);
    if (i >= 0) return { name: qn, i };
  }
  return null;
}

export function play(key, name = '') {
  const hit = find(key, name);
  if (!hit) return;
  start(hit.name, hit.i);
}

function start(name, index) {
  const list = queues.get(name) || [];
  const item = list[index];
  if (!item) return;
  const same = cur.playing && cur.item && cur.item.key === item.key;
  cur.queue = name;
  cur.index = index;
  cur.item = item;
  cur.playing = true;
  if (!same) {
    renderScreen(true);
    screenKey = `playing:${item.key}`;
    announce(`${t('nowPlaying')}: ${item.title}, ${range(item)}`);
  }
  sync();
  // On narrow screens the player docks above the content: make sure it is seen.
  if (window.matchMedia('(max-width: 1023px)').matches) {
    const r = rail.getBoundingClientRect();
    if (r.bottom < 0 || r.top > window.innerHeight) rail.scrollIntoView({ behavior: scrollBehavior(), block: 'start' });
  }
}

export function step(dir) {
  const list = queues.get(cur.queue) || [];
  if (!list.length) return false;
  if (!cur.playing) { start(cur.queue, Math.max(0, cur.index)); return true; } // first press plays the cued moment
  const i = cur.index + dir;
  if (i < 0 || i >= list.length) return false;
  start(cur.queue, i);
  return true;
}

export const state = () => ({ ...cur });

function renderScreen(autoplay) {
  const item = cur.item;
  if (!item) { screen.replaceChildren(); return; }
  if (!cur.playing) {
    screen.replaceChildren(
      el('button', { type: 'button', class: 'poster', onclick: () => start(cur.queue, Math.max(0, cur.index)) },
        el('span', { class: 'sr-only', text: `${t('play')}: ` }),
        el('span', { class: 'sr-only', lang: langOf(item.channel), text: `${item.title}, ` }),
        thumb(item, { duration: false }),
        el('span', { class: 'poster-play', 'aria-hidden': 'true' }, icon('play')),
        el('span', { class: 'poster-cta tnum', text: item.n ? `${item.n} · ${clock(item.start)}` : clock(item.start) }),
      ),
    );
    return;
  }
  if (isMock || !YT_ID.test(item.video_id)) {
    screen.replaceChildren(el('div', { class: 'player-mock', role: 'img', 'aria-label': `${t('mockPlayer')}. ${t('mockPlayerSub', clock(item.start))}` },
      el('span', { class: 'mock-time', text: clock(item.start) }),
      el('span', { class: 'mock-title', text: t('mockPlayer') }),
      el('span', { class: 'mock-sub', text: t('mockPlayerSub', clock(item.start)) }),
    ));
    return;
  }
  screen.replaceChildren(el('iframe', {
    src: embedUrl(item.video_id, item.start, autoplay),
    title: `${item.title} (${range(item)})`,
    allow: 'autoplay; encrypted-media; picture-in-picture; fullscreen',
    allowfullscreen: true,
    referrerpolicy: 'strict-origin-when-cross-origin',
  }));
}

function sync() {
  if (!rail) return;
  const item = cur.item;
  mode = !item ? 'hidden' : cur.playing ? 'playing' : 'cued';
  if (mode !== 'playing') {
    const sk = item ? `cued:${item.key}` : 'none';
    if (sk !== screenKey) { renderScreen(false); screenKey = sk; }
  }
  rail.hidden = mode === 'hidden';
  rail.dataset.mode = mode;
  document.body.classList.toggle('has-rail', mode !== 'hidden');
  document.body.classList.toggle('is-playing', mode === 'playing');

  document.documentElement.classList.toggle('is-playing', mode === 'playing');

  // Now-playing caption: rebuilt only when what it shows changes.
  const list = item ? queues.get(cur.queue) || [] : [];
  const key = item ? [item.key, cur.queue, cur.index, cur.playing, list.length, lang()].join('|') : '';
  if (key !== npKey) {
    npKey = key;
    if (!item) {
      np.replaceChildren();
    } else {
      const head = el('p', { class: 'np-title' });
      if (item.n) head.append(disc(item.n, item.channel, cur.playing ? 'is-here' : ''));
      head.append(el('span', { lang: langOf(item.channel), text: item.title }));
      np.replaceChildren(...[
        head,
        el('p', { class: 'np-meta' }, metaLine(lineBadge(item.channel), dateText(item.upload_date), el('span', { class: 'tnum', text: range(item) }))),
        YT_ID.test(item.video_id) && !isMock
          ? el('a', { class: 'np-out', href: watchUrl(item.video_id, item.start), target: '_blank', rel: 'noopener noreferrer', 'aria-label': t('openYTAria', item.title) }, el('span', { text: t('openYT') }), icon('out'))
          : null,
      ].filter(Boolean));
    }
  }

  // Transport: same nodes, new state.
  const many = list.length > 1;
  transport.hidden = !item;
  tb.prev.hidden = !many;
  tb.pos.hidden = !many;
  tb.next.hidden = !many;
  tb.close.hidden = !cur.playing;
  tb.prev.lastChild.textContent = t('prevMoment');
  tb.next.firstChild.textContent = t('nextMoment');
  tb.close.setAttribute('aria-label', t('closePlayer'));
  tb.pos.textContent = many ? t('momentOf', cur.index + 1, list.length) : '';
  setDisabled(tb.prev, !cur.playing || cur.index <= 0);
  setDisabled(tb.next, cur.playing && cur.index >= list.length - 1);

  // Mark the playing moment everywhere it appears.
  const playingKey = cur.playing && item ? item.key : '';
  for (const node of $$('[data-play-key]')) {
    const on = !!playingKey && node.dataset.playKey === playingKey;
    node.classList.toggle('is-playing', on);
    if (on) node.setAttribute('aria-current', 'true');
    else node.removeAttribute('aria-current');
  }
}

function setDisabled(btn, off) {
  if (off) btn.setAttribute('aria-disabled', 'true');
  else btn.removeAttribute('aria-disabled');
}

export function refresh() { sync(); }

/** Re-render captions after a language switch without restarting a real video. */
export function relabel() {
  npKey = '';
  if (mode !== 'playing') screenKey = '';
  else if (isMock) renderScreen(false);
  sync();
}

export function closePlayer() {
  const back = lastTrigger && document.contains(lastTrigger) ? lastTrigger : null;
  cur.playing = false;
  const list = queues.get(cur.queue) || [];
  if (!list.length) { cur.item = null; cur.queue = ''; cur.index = -1; }
  sync();
  if (back) back.focus({ preventScroll: true });
}

export const isPlaying = () => cur.playing;
export const playingVideo = () => (cur.playing && cur.item ? cur.item.video_id : '');
