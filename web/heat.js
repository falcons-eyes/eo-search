// Scene heatmap (v5): under each result's timeline, how close every part of the
// interview is to the question, so a long video shows where to look. One hue,
// five steps (sequential); the darkest step is the closest. Pointer shortcut only:
// a click plays the part under the pointer; the moment buttons below stay the
// keyboard and screen-reader route, and the strip says in text how many parts are close.
import { el, clock, momentKey } from './dom.js';
import { t } from './i18n.js';
import * as player from './player.js';

const LEVELS = 4;            // h-1..h-4; 0 draws nothing
const HOT = 0.54;            // "close" = level 3 and up (see level())
const ID = /^[A-Za-z0-9_-]{11}$/;

/** Validate the /api/viz/heat body into {video_id: {duration, segs: [{start, end, score, chunk_id}]}}. */
export function sanitizeHeat(body) {
  const out = {};
  const vids = body && typeof body.videos === 'object' && body.videos ? body.videos : {};
  for (const [vid, v] of Object.entries(vids)) {
    if (!ID.test(vid) || !v || !Array.isArray(v.segs)) continue;
    const dur = Number(v.duration) || 0;
    const segs = [];
    for (const s of v.segs.slice(0, 2000)) {
      if (!Array.isArray(s) || s.length < 3) continue;
      const start = Number(s[0]), end = Number(s[1]), score = Number(s[2]);
      if (![start, end, score].every(Number.isFinite) || end < start || start < 0) continue;
      segs.push({ start, end, score: Math.min(1, Math.max(0, score)), chunk_id: typeof s[3] === 'string' ? s[3].slice(0, 80) : '' });
    }
    if (dur > 0 && segs.length) out[vid] = { duration: dur, segs };
  }
  return out;
}

const level = (score) => Math.min(LEVELS, Math.ceil(score * LEVELS - 0.15));

/** Add the heat strip to a `.tl` track built by dom.timeline(). Idempotent. */
export function paintHeat(track, video, heat) {
  if (!track || !heat || !heat.segs.length) return;
  const old = track.querySelector('.tl-heat');
  if (old) old.remove();
  const dur = Number(video.duration) || heat.duration;
  if (!dur) return;
  const strip = el('div', { class: 'tl-heat', 'aria-hidden': 'true' });
  for (const s of heat.segs) {
    const lv = level(s.score);
    if (lv <= 0) continue;
    const cell = el('span', { class: `tl-cell h-${lv}`, title: `${clock(s.start)}–${clock(s.end)} · ${t(lv >= 3 ? 'heatNear' : 'heatSome')}` });
    cell.style.left = `${(Math.min(s.start, dur) / dur) * 100}%`;
    cell.style.width = `${Math.max(0.4, ((Math.min(s.end, dur) - Math.min(s.start, dur)) / dur) * 100)}%`;
    strip.append(cell);
  }
  strip.addEventListener('click', (e) => {
    const r = strip.getBoundingClientRect();
    const at = ((e.clientX - r.left) / r.width) * dur;
    const seg = heat.segs.find((s) => at >= s.start && at < s.end) || heat.segs.reduce((a, b) => (Math.abs(b.start - at) < Math.abs(a.start - at) ? b : a));
    const m = { video_id: video.video_id, chunk_id: seg.chunk_id || '', start: seg.start, end: seg.end, title: video.title,
      channel: video.channel, upload_date: video.upload_date, duration: dur, snippet: '', n: 0 };
    player.appendQueue('heat', [m]);
    player.play(momentKey(m), 'heat');
  });
  const near = heat.segs.filter((s) => s.score >= HOT).length;
  track.insertBefore(strip, track.querySelector('.tl-rail'));
  track.classList.add('has-heat');
  let note = track.querySelector('.tl-heat-note');
  if (!note) { note = el('span', { class: 'sr-only tl-heat-note' }); track.append(note); }
  note.textContent = t('heatSr', near, heat.segs.length);
}

/** The legend shown once above a list of results with heat. */
export function heatLegend() {
  return el('p', { class: 'heat-legend' },
    el('span', { class: 'heat-scale', 'aria-hidden': 'true' }, ...Array.from({ length: LEVELS }, (_, i) => el('span', { class: `tl-cell h-${i + 1}` }))),
    el('span', { text: t('heatLegend') }));
}
