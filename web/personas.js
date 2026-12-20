// "CEO와 대화": persona cards, the avatar, the disclaimer and the profile sheet.
// Data comes from GET /api/personas(/{id}) (or the sample-mode stub); every
// field is validated here and only ever written with textContent.
//
// A persona is an AI reconstruction of someone from their EO interviews, never
// the person: every surface that shows one also shows the disclaimer.

import { t, lang, formatNumber, formatDate } from './i18n.js';
import { el, icon, clock, thumb, lineBadge, metaLine, langOf } from './dom.js';

export const PID_RE = /^[a-z0-9-]{2,48}$/;
const VID_RE = /^[A-Za-z0-9_-]{6,32}$/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}/;
export const KINDS = ['founder', 'ceo', 'investor'];

const str = (v, n) => (typeof v === 'string' ? v.replace(/\s+/g, ' ').trim().slice(0, n) : '');
const pair = (o, n) => {
  if (typeof o === 'string') return { ko: str(o, n), en: str(o, n) };
  return o && typeof o === 'object' ? { ko: str(o.ko, n), en: str(o.en, n) } : { ko: '', en: '' };
};
const has = (p) => !!(p.ko || p.en);
const int = (v) => Math.max(0, Math.floor(Number(v) || 0));
const day = (v) => (typeof v === 'string' && DATE_RE.test(v) ? v.slice(0, 10) : '');
const arr = (v) => (Array.isArray(v) ? v : []);

/** Text in the UI language, else the other one. */
export const pk = (o) => (o && (o[lang()] || o.ko || o.en)) || '';

export function sanitizeCard(raw) {
  if (!raw || typeof raw !== 'object' || typeof raw.id !== 'string' || !PID_RE.test(raw.id)) return null;
  const name = pair(raw.name, 60);
  if (!has(name)) return null;
  const era = raw.era && typeof raw.era === 'object' ? { first: day(raw.era.first), last: day(raw.era.last) } : { first: '', last: '' };
  return {
    id: raw.id,
    name,
    company: pair(raw.company, 80),
    role: pair(raw.role, 60),
    kind: KINDS.includes(raw.kind) ? raw.kind : 'founder',
    channel: ['ko', 'en', 'both'].includes(raw.channel) ? raw.channel : 'ko',
    n_videos: int(raw.n_videos),
    featured: raw.featured === true,
    thumb_video_id: typeof raw.thumb_video_id === 'string' && VID_RE.test(raw.thumb_video_id) ? raw.thumb_video_id : '',
    tagline: pair(raw.tagline, 90),
    topics: arr(raw.topics).map((x) => pair(x, 60)).filter(has).slice(0, 4),
    era,
  };
}

/** GET /api/personas/{id}: a Card plus the public profile. style.voice / do / dont are never read. */
export function sanitizeDetail(raw) {
  const card = sanitizeCard(raw);
  if (!card) return null;
  const videos = [];
  const seen = new Set();
  for (const v of arr(raw.videos)) {
    if (!v || typeof v !== 'object' || typeof v.video_id !== 'string' || !VID_RE.test(v.video_id) || seen.has(v.video_id)) continue;
    seen.add(v.video_id);
    videos.push({
      video_id: v.video_id,
      title: str(v.title, 300),
      channel: v.channel === 'EO Korea' ? 'EO Korea' : 'EO',
      upload_date: day(v.upload_date),
      duration: v.duration == null ? null : int(v.duration) || null,
    });
    if (videos.length >= 60) break;
  }
  // A moment is playable only when its video is one of this person's videos.
  const at = (x) => (x && typeof x.video_id === 'string' && seen.has(x.video_id) ? { video_id: x.video_id, start: int(x.start) } : { video_id: '', start: 0 });
  const starters = (l) => arr(l).map((x) => str(x, 200)).filter(Boolean).slice(0, 4);
  const st = raw.starters && typeof raw.starters === 'object' ? raw.starters : {};
  return {
    ...card,
    lang: raw.lang === 'en' ? 'en' : 'ko',
    bio: pair(raw.bio, 700),
    beliefs: arr(raw.beliefs).map((b) => ({ text: pair(b && b.text, 280), ...at(b) })).filter((b) => has(b.text)).slice(0, 8),
    stories: arr(raw.stories).map((s) => ({ title: pair(s && s.title, 90), summary: pair(s && s.summary, 500), ...at(s) })).filter((s) => has(s.title) || has(s.summary)).slice(0, 5),
    quotes: arr(raw.quotes).map((q) => ({ text: str(q && q.text, 120), ...at(q) })).filter((q) => q.text).slice(0, 6),
    style: { summary: pair(raw.style && raw.style.summary, 300) },
    starters: { ko: starters(st.ko), en: starters(st.en) },
    videos,
    disclaimer: pair(raw.disclaimer, 400),
  };
}

// ---------------------------------------------------------------------------
// Words
// ---------------------------------------------------------------------------
export const nameOf = (p) => pk(p.name);
export const companyRole = (p) => [pk(p.company), pk(p.role)].filter(Boolean).join(' · ');
const yearOf = (d) => (d ? d.slice(0, 4) : '');
/** "2019–2023" (or one year). */
export function eraYears(p) {
  const a = yearOf(p.era.first);
  const b = yearOf(p.era.last) || a;
  return !a ? '' : a === b ? a : `${a}–${b}`;
}
/** Channel badges for where their videos are. */
export const channelBadges = (p) => (p.channel === 'both' ? ['EO Korea', 'EO'] : [p.channel === 'en' ? 'EO' : 'EO Korea']).map((c) => lineBadge(c));
export function eraText(p) {
  const a = yearOf(p.era.first);
  const b = yearOf(p.era.last) || a;
  return a ? t('ceoEra', a, b) : '';
}

/** The disclaimer (spec rule 3). The server's own wording wins when it sends one. */
export function disclaimerText(p) {
  if (!p) return t('disclaimerGeneric'); // profile not in (yet), or no longer published
  const own = p.disclaimer && p.disclaimer[lang()];
  if (own) return own;
  return t('disclaimer', nameOf(p), formatNumber(Math.max(1, p.n_videos || (p.videos ? p.videos.length : 0) || 1)));
}

/** Korean names show the given name (two syllables); others their initials. */
export function initials(name) {
  const s = String(name || '').trim();
  if (!s) return '·';
  if (/^[가-힣]{2,4}$/.test(s)) return s.length >= 3 ? s.slice(-2) : s;
  const words = s.split(/\s+/).filter(Boolean);
  const first = (w) => Array.from(w)[0] || '';
  return (words.length > 1 ? first(words[0]) + first(words[words.length - 1]) : Array.from(s).slice(0, 2).join('')).toUpperCase();
}

/** A round initials mark. Decorative: the name is always written next to it. */
export function avatar(p, size = 'md') {
  return el('span', { class: `av av-${size}`, 'aria-hidden': 'true' }, el('span', { class: 'av-in', text: initials(nameOf(p)) }));
}

/** The small "AI 재구성" tag. */
export const aiTag = () => el('span', { class: 'ai-tag', text: t('aiTag') });

/** The persistent disclaimer line. Never dismissable. */
export function disclaimerLine(p, { id = null, cls = '' } = {}) {
  return el('p', { class: `p-note${cls ? ` ${cls}` : ''}`, id }, icon('info'), el('span', { text: disclaimerText(p) }));
}

const thumbOf = (p) => ({ video_id: p.thumb_video_id || '', channel: p.channel === 'en' ? 'EO' : 'EO Korea', duration: null });

// ---------------------------------------------------------------------------
// Cards (gallery and home row)
// ---------------------------------------------------------------------------
/**
 * One person. The name is the link (it carries the whole card with a
 * stretched hit area), so the accessible name stays short; the rest is
 * readable text inside the same list item.
 */
export function personaCard(p, href, { headingLevel = 'h3' } = {}) {
  const name = nameOf(p);
  const tid = `pc-${p.id}`;
  const facts = [p.n_videos ? t('ceoVideos', formatNumber(p.n_videos)) : '', eraYears(p)].filter(Boolean);
  return el('li', { class: `pcard kind-${p.kind}` },
    el('span', { class: 'pcard-media' }, thumb(thumbOf(p), { duration: false })),
    el('div', { class: 'pcard-body' },
      el(headingLevel, { class: 'pcard-name', id: tid },
        el('a', { class: 'pcard-hit', href, 'data-nav': true },
          el('span', { text: name }), el('span', { class: 'sr-only', text: t('ceoTalk') }))),
      companyRole(p) ? el('p', { class: 'pcard-role', text: companyRole(p) }) : null,
      pk(p.tagline) ? el('p', { class: 'pcard-tag', text: pk(p.tagline) }) : null,
      p.topics.length ? el('ul', { class: 'pcard-topics', role: 'list', 'aria-label': t('profileTopics') },
        ...p.topics.slice(0, 3).map((x) => el('li', { class: 'topic', text: pk(x) }))) : null,
      el('p', { class: 'pcard-facts tnum' }, ...facts.map((f, i) => [i ? el('span', { class: 'sep', 'aria-hidden': 'true', text: '·' }) : null, el('span', { text: f })]).flat().filter(Boolean)),
    ),
  );
}

export const ghostPersonaCards = (n) => Array.from({ length: n }, () => el('li', { class: 'pcard is-ghost', 'aria-hidden': 'true' },
  el('span', { class: 'pcard-media' }, el('span', { class: 'thumb' })),
  el('span', { class: 'pcard-body' }, el('span', { class: 'ghost-line short' }), el('span', { class: 'ghost-line' }))));

// ---------------------------------------------------------------------------
// Profile: moments the player can play, and the sheet
// ---------------------------------------------------------------------------
export const momentAt = (p, x) => {
  const v = p.videos.find((y) => y.video_id === x.video_id);
  if (!v) return null;
  return {
    video_id: v.video_id, title: v.title, channel: v.channel, upload_date: v.upload_date, duration: v.duration,
    start: x.start, end: x.start + 45, chunk_id: `pf:${v.video_id}@${x.start}`, snippet: '',
  };
};

/** The player queue for the profile: every belief, story and quote that has a moment, in order. */
export function profileQueue(p) {
  const out = [];
  const keys = new Set();
  for (const x of [...p.beliefs, ...p.stories, ...p.quotes]) {
    const m = momentAt(p, x);
    if (m && !keys.has(m.chunk_id)) { keys.add(m.chunk_id); out.push(m); }
  }
  // Videos with no listed moment still play from the start.
  for (const v of p.videos) {
    const m = momentAt(p, { video_id: v.video_id, start: 0 });
    if (!keys.has(m.chunk_id)) { keys.add(m.chunk_id); out.push(m); }
  }
  return out;
}

function playBtn(p, x, queue) {
  const m = momentAt(p, x);
  if (!m) return null;
  return el('button', { type: 'button', class: 'pf-play', 'data-play-key': m.chunk_id, 'data-queue': queue },
    icon('play'),
    el('span', { class: 'tnum', text: clock(m.start) }),
    el('span', { class: 'sr-only', lang: langOf(m.channel), text: ` ${t('playFrom', clock(m.start))}: ${m.title}` }));
}

/**
 * The profile, as the content of a dialog. `videoHref(id)` links a video
 * page; `queue` names the player queue that holds the profile's moments.
 */
export function profileContent(p, { videoHref, queue, headingId }) {
  const name = nameOf(p);
  const sec = (key, title, ...body) => el('section', { class: `pf-sec pf-${key}`, 'aria-labelledby': `pf-${key}-h` },
    el('h3', { class: 'pf-h', id: `pf-${key}-h`, text: title }), ...body);
  const out = [];
  out.push(el('div', { class: 'pf-id' },
    avatar(p, 'lg'),
    el('div', { class: 'pf-id-text' },
      el('h2', { class: 'pf-name', id: headingId, tabindex: '-1' }, el('span', { text: name }), ' ', aiTag()),
      companyRole(p) ? el('p', { class: 'pf-role', text: companyRole(p) }) : null,
      el('p', { class: 'pf-era tnum', text: [eraText(p), p.n_videos ? t('ceoVideos', formatNumber(p.n_videos)) : ''].filter(Boolean).join(' · ') }),
    )));
  out.push(disclaimerLine(p, { cls: 'is-sheet' }));
  if (pk(p.bio)) out.push(sec('bio', t('profileBio'), el('p', { class: 'pf-bio', text: pk(p.bio) })));
  if (p.topics.length) {
    out.push(sec('topics', t('profileTopics'), el('ul', { class: 'pf-topics', role: 'list' }, ...p.topics.map((x) => el('li', { class: 'topic', text: pk(x) })))));
  }
  if (p.beliefs.length) {
    out.push(sec('beliefs', t('profileBeliefs'), el('ol', { class: 'pf-list', role: 'list' },
      ...p.beliefs.map((b) => el('li', { class: 'pf-item' }, el('p', { class: 'pf-text', text: pk(b.text) }), playBtn(p, b, queue))))));
  }
  if (p.stories.length) {
    out.push(sec('stories', t('profileStories'), el('ol', { class: 'pf-list', role: 'list' },
      ...p.stories.map((s) => el('li', { class: 'pf-item pf-story' },
        el('div', {},
          pk(s.title) ? el('p', { class: 'pf-story-t', text: pk(s.title) }) : null,
          pk(s.summary) ? el('p', { class: 'pf-text', text: pk(s.summary) }) : null),
        playBtn(p, s, queue))))));
  }
  if (p.quotes.length) {
    out.push(sec('quotes', t('profileQuotes'),
      el('ul', { class: 'pf-quotes', role: 'list' }, ...p.quotes.map((q) => el('li', { class: 'pf-quote' },
        el('blockquote', { lang: p.lang, text: q.text }), playBtn(p, q, queue)))),
      el('p', { class: 'pf-fine', text: t('profileQuotesNote') })));
  }
  if (pk(p.style.summary)) out.push(sec('style', t('profileStyle'), el('p', { class: 'pf-text', text: pk(p.style.summary) })));
  if (p.videos.length) {
    out.push(sec('videos', t('profileVideos', formatNumber(p.videos.length)), el('ul', { class: 'pf-videos', role: 'list' },
      ...p.videos.map((v, i) => el('li', {},
        el('a', { class: 'pf-video', href: videoHref(v.video_id), 'data-nav': true },
          thumb(v, { duration: true }),
          el('span', { class: 'pf-video-text' },
            el('span', { class: 'pf-video-title', lang: langOf(v.channel), text: v.title }),
            el('span', { class: 'pf-video-meta' }, metaLine(lineBadge(v.channel), formatDate(v.upload_date), i === 0 && p.thumb_video_id === v.video_id ? t('profileMain') : null)))))))));
  }
  return out;
}
