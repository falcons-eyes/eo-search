// Small DOM + formatting helpers. Every string goes through textContent or
// setAttribute; nothing here parses HTML.

import { t, lang, formatDate } from './i18n.js';

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') node.className = v;
    else if (k === 'text') node.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? '' : String(v));
  }
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) node.append(c);
  return node;
}

const SVG_NS = 'http://www.w3.org/2000/svg';
const ICONS = {
  play: ['M8 5.2v13.6a.6.6 0 0 0 .9.5l10.6-6.8a.6.6 0 0 0 0-1L8.9 4.7a.6.6 0 0 0-.9.5z'],
  out: ['M14 4h6v6', 'M20 4l-9 9', 'M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5'],
  close: ['M6 6l12 12', 'M18 6L6 18'],
  retry: ['M4 12a8 8 0 1 0 2.3-5.6', 'M4 4v5h5'],
  link: ['M10 14a4.5 4.5 0 0 0 6.4 0l3-3a4.5 4.5 0 0 0-6.4-6.4l-1.2 1.2', 'M14 10a4.5 4.5 0 0 0-6.4 0l-3 3a4.5 4.5 0 0 0 6.4 6.4l1.2-1.2'],
  copy: ['M9 9h10v11H9z', 'M5 15V4h10'],
  prev: ['M15 6l-6 6 6 6'],
  next: ['M9 6l6 6-6 6'],
  arrow: ['M5 12h14', 'M13 6l6 6-6 6'],
  info: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M12 11v5', 'M12 8h.01'],
  back: ['M19 12H5', 'M11 6l-6 6 6 6'],
  search: ['M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13z', 'M20 20l-4.8-4.8'],
  plus: ['M12 5v14', 'M5 12h14'],
  keyboard: ['M3 7h18v10H3z', 'M7 10h.01', 'M11 10h.01', 'M15 10h.01', 'M8 14h8'],
  follow: ['M5 5v6a4 4 0 0 0 4 4h10', 'M15 11l4 4-4 4'],
  send: ['M12 19V5', 'M6 11l6-6 6 6'],
  stop: ['M7 7h10v10H7z'],
  edit: ['M4 20h4L19 9l-4-4L4 16z', 'M13 7l4 4'],
  down: ['M12 5v14', 'M6 13l6 6 6-6'],
  chev: ['M9 6l6 6-6 6'],
  clock: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M12 7v5l3 2'],
  grid: ['M4 4h7v7H4z', 'M13 4h7v7h-7z', 'M4 13h7v7H4z', 'M13 13h7v7h-7z'],
  chat: ['M20 15a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z', 'M8 9h8', 'M8 12.5h5'],
  person: ['M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z', 'M4.5 20a7.5 7.5 0 0 1 15 0'],
  chart: ['M4 19h16', 'M5 15c3-1 4-7 7-7s4 4 7 2'],
  map: ['M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18z', 'M8.5 9.5h.01', 'M15 8h.01', 'M14 15h.01', 'M9 15.5h.01'],
};
export function icon(name, cls = '') {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  svg.setAttribute('class', `icon icon-${name}${cls ? ` ${cls}` : ''}`);
  for (const d of ICONS[name]) {
    const p = document.createElementNS(SVG_NS, 'path');
    p.setAttribute('d', d);
    svg.append(p);
  }
  return svg;
}

// ---------------------------------------------------------------------------
// Formatting
// ---------------------------------------------------------------------------
export function clock(sec) {
  const s = Math.max(0, Math.floor(Number(sec) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${String(m).padStart(2, '0')}:${ss}`;
}
export const range = (s) => `${clock(s.start)}–${clock(s.end)}`;
export const momentKey = (m) => m.chunk_id || `${m.video_id}@${Math.floor(m.start)}`;
export const chCode = (c) => (c === 'EO Korea' ? 'ko' : 'en');
/** Language of a video's title and transcript, from its channel. */
export const langOf = (c) => (c === 'EO Korea' ? 'ko' : 'en');
export const channelLabel = (c) => (c === 'EO Korea' ? t('channelKo') : t('channelEn'));
export const YT_ID = /^[A-Za-z0-9_-]{11}$/;

export function watchUrl(videoId, start = 0) {
  const tParam = start > 0 ? `&t=${Math.floor(start)}s` : '';
  return `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}${tParam}`;
}
export function embedUrl(videoId, start, autoplay = true) {
  const p = new URLSearchParams({ start: String(Math.floor(start || 0)), rel: '0', playsinline: '1', hl: lang(), modestbranding: '1' });
  if (autoplay) p.set('autoplay', '1');
  return `https://www.youtube-nocookie.com/embed/${encodeURIComponent(videoId)}?${p}`;
}

const num = (v, d = 0) => (Number.isFinite(Number(v)) ? Number(v) : d);

/** Normalise a Source object from the API; drops junk, never trusts types. */
export function sanitizeSource(raw, fallbackN) {
  if (!raw || typeof raw !== 'object') return null;
  const n = Number.parseInt(raw.n ?? fallbackN, 10);
  if (!Number.isFinite(n) || n < 1) return null;
  const start = Math.max(0, num(raw.start));
  const end = Math.max(start, num(raw.end, start));
  const duration = raw.duration == null ? null : Math.max(0, num(raw.duration)) || null;
  return {
    n,
    chunk_id: typeof raw.chunk_id === 'string' ? raw.chunk_id.slice(0, 80) : '',
    video_id: String(raw.video_id || '').slice(0, 32),
    channel: raw.channel === 'EO Korea' ? 'EO Korea' : 'EO',
    title: String(raw.title || '').slice(0, 300),
    upload_date: String(raw.upload_date || '').slice(0, 10),
    duration,
    start,
    end,
    snippet: String(raw.snippet || '').slice(0, 600),
  };
}
export function sanitizeSources(list) {
  const seen = new Set();
  const out = [];
  (Array.isArray(list) ? list : []).forEach((raw, i) => {
    const s = sanitizeSource(raw, i + 1);
    if (!s || seen.has(s.n)) return;
    seen.add(s.n);
    out.push(s);
  });
  return out;
}
export function sanitizeVideo(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const id = String(raw.video_id || '');
  if (!id) return null;
  return {
    video_id: id.slice(0, 32),
    title: String(raw.title || '').slice(0, 300),
    channel: raw.channel === 'EO Korea' ? 'EO Korea' : 'EO',
    upload_date: String(raw.upload_date || '').slice(0, 10),
    duration: raw.duration == null ? null : Math.max(0, num(raw.duration)) || null,
  };
}

// ---------------------------------------------------------------------------
// Shared visual atoms
// ---------------------------------------------------------------------------

/** Channel "line" badge: coloured disc + name. */
export function lineBadge(channel) {
  return el('span', { class: `line-badge line-${chCode(channel)}` },
    el('span', { class: 'line-dot', 'aria-hidden': 'true' }),
    el('span', { text: channelLabel(channel) }),
  );
}

/** Numbered station disc. */
export function disc(n, channel, extra = '') {
  return el('span', { class: `disc line-${chCode(channel)}${extra ? ` ${extra}` : ''}`, 'aria-hidden': 'true', text: String(n) });
}

export function metaLine(...parts) {
  const items = parts.filter(Boolean);
  return el('span', { class: 'meta-line' }, ...items.map((p, i) => [i ? el('span', { class: 'sep', 'aria-hidden': 'true', text: '·' }) : null, typeof p === 'string' ? el('span', { text: p }) : p]));
}

let mockThumbs = false;
export function setMockThumbs(v) { mockThumbs = v; }

/** Video thumbnail. Lazy <img> from i.ytimg.com, or a drawn placeholder (mock / bad id / load error). */
export function thumb(video, { duration = true } = {}) {
  const ch = chCode(video.channel);
  const box = el('span', { class: `thumb line-${ch}` });
  const fallback = () => {
    box.classList.add('thumb-ph');
    box.replaceChildren(
      el('span', { class: 'thumb-ph-line', 'aria-hidden': 'true' }),
      el('span', { class: 'thumb-ph-mark', 'aria-hidden': 'true', text: ch === 'ko' ? 'KR' : 'EN' }),
    );
    if (duration && video.duration) box.append(el('span', { class: 'thumb-dur', text: clock(video.duration) }));
  };
  if (mockThumbs || !YT_ID.test(video.video_id)) {
    fallback();
    return box;
  }
  const img = el('img', {
    src: `https://i.ytimg.com/vi/${encodeURIComponent(video.video_id)}/mqdefault.jpg`,
    alt: '',
    loading: 'lazy',
    decoding: 'async',
    width: '320',
    height: '180',
    referrerpolicy: 'no-referrer',
  });
  img.addEventListener('error', fallback, { once: true });
  box.append(img);
  if (duration && video.duration) box.append(el('span', { class: 'thumb-dur', text: clock(video.duration) }));
  return box;
}

/**
 * The video as a line: full duration end to end, moments as stations at their
 * start time. Every line uses the same scale grammar (0 → duration).
 */
export function timeline(video, moments, { queue = '' } = {}) {
  const dur = Number(video.duration) || 0;
  if (!dur || !moments.length) return null;
  const ch = chCode(video.channel);
  const track = el('div', { class: `tl line-${ch}` });
  // Pointer shortcut only: every stop repeats a moment button listed right
  // below it (the equivalent control for keyboard and screen-reader users).
  const rail = el('div', { class: 'tl-rail', 'aria-hidden': 'true' });
  track.append(rail);
  const seen = [];
  for (const m of moments) {
    const pct = Math.min(100, Math.max(0, (m.start / dur) * 100));
    // Avoid exact overlaps: nudge stations that land on top of each other.
    let p = pct;
    while (seen.some((x) => Math.abs(x - p) < 2.2)) p = Math.min(100, p + 2.4);
    seen.push(p);
    const stop = el('button', {
      type: 'button',
      class: 'tl-stop',
      'data-play-key': momentKey(m),
      'data-queue': queue,
      tabindex: '-1',
      title: t('playAt', clock(m.start)),
    });
    stop.style.setProperty('--at', `${p}%`); // CSSOM; allowed under style-src 'self'
    rail.append(stop);
  }
  track.append(el('div', { class: 'tl-scale', 'aria-hidden': 'true' },
    el('span', { text: '00:00' }),
    el('span', { text: clock(dur) }),
  ));
  return track;
}

export const dateText = (iso) => formatDate(iso);

// ---------------------------------------------------------------------------
// Live announcements + toast
// ---------------------------------------------------------------------------
let statusEl = null;
let toastEl = null;
let toastTimer = 0;
export function initLive() {
  statusEl = document.getElementById('status');
  toastEl = document.getElementById('toast');
}
export function announce(msg) {
  if (!statusEl) return;
  statusEl.textContent = '';
  // Re-set on the next frame so identical messages are re-announced.
  requestAnimationFrame(() => { statusEl.textContent = msg; });
}
export function toast(msg) {
  if (!toastEl) return;
  clearTimeout(toastTimer);
  toastEl.textContent = msg;
  toastEl.classList.add('is-on');
  toastTimer = setTimeout(() => {
    toastEl.classList.remove('is-on');
    // Gone from the screen, gone from the accessibility tree.
    toastTimer = setTimeout(() => { toastEl.textContent = ''; }, 250);
  }, 2600);
}

export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch { /* fall through */ }
  try {
    const ta = el('textarea', { class: 'clip-buffer', readonly: true, 'aria-hidden': 'true' });
    ta.value = text;
    document.body.append(ta);
    ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    return ok;
  } catch {
    return false;
  }
}

export const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
export const scrollBehavior = () => (reducedMotion.matches ? 'auto' : 'smooth');
