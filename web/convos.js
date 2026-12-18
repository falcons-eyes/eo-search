// Recent conversations, kept on this device only (localStorage).
// Stores just what is needed to reopen a thread: the question text of each
// turn, its answer_id (null when the server did not save it) and a title.
// A "CEO와 대화" chat also keeps who it was with ({id, name{ko,en}}), so the
// list can show it apart and reopen it inside that persona.
// Never answer text, never sources.

const KEY = 'eo-search.convos';
const MAX = 20;
const MAX_TURNS = 10;
const ID_RE = /^[A-Za-z0-9_-]{10,16}$/;
const PID_RE = /^[a-z0-9-]{2,48}$/;
const str = (v, n) => (typeof v === 'string' ? v.trim().slice(0, n) : '');

function cleanPersona(p) {
  if (!p || typeof p !== 'object' || !PID_RE.test(p.id)) return null;
  const name = p.name && typeof p.name === 'object' ? { ko: str(p.name.ko, 60), en: str(p.name.en, 60) } : { ko: '', en: '' };
  return { id: p.id, name }; // the name may still be unknown (profile not loaded when saved)
}

function read() {
  try {
    const raw = JSON.parse(localStorage.getItem(KEY) || '[]');
    return Array.isArray(raw) ? raw.map(clean).filter(Boolean) : [];
  } catch {
    return [];
  }
}

function write(list) {
  try { localStorage.setItem(KEY, JSON.stringify(list.slice(0, MAX))); } catch { /* storage blocked or full */ }
}

function clean(c) {
  if (!c || typeof c !== 'object' || typeof c.id !== 'string') return null;
  const turns = (Array.isArray(c.turns) ? c.turns : [])
    .filter((x) => x && typeof x.q === 'string' && x.q.trim())
    .map((x) => ({ q: x.q.slice(0, 500), a: typeof x.a === 'string' && ID_RE.test(x.a) ? x.a : null }))
    .slice(-MAX_TURNS);
  if (!turns.length) return null;
  return {
    id: c.id.slice(0, 24),
    title: (typeof c.title === 'string' && c.title.trim() ? c.title : String(turns[0].q)).slice(0, 120),
    turns,
    at: Number(c.at) || 0,
    persona: cleanPersona(c.persona),
  };
}

export const newId = () => `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;

export function list() { return read(); }

/** The newest saved answer of a conversation: what `?t=` reopens. */
export function lastAnswer(c) {
  for (let i = c.turns.length - 1; i >= 0; i -= 1) if (c.turns[i].a) return c.turns[i].a;
  return null;
}

/** Upsert a conversation and move it to the top. Conversations with no saved answer are not kept. */
export function save(c) {
  const entry = clean({ ...c, at: Date.now() });
  const rest = read().filter((x) => x.id !== c.id);
  if (!entry || !lastAnswer(entry)) { write(rest); return; }
  write([entry, ...rest]);
}

export function findByAnswer(id) {
  if (!id) return null;
  return read().find((c) => c.turns.some((x) => x.a === id)) || null;
}

export function remove(id) { write(read().filter((x) => x.id !== id)); }

export function clear() {
  try { localStorage.removeItem(KEY); } catch { /* ignore */ }
}
