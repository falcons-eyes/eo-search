// Client for the eo-search API (see docs/API.md, v1 + v2 + v3).
// /api/ask is POST + text/event-stream, so it is read with fetch + ReadableStream
// (EventSource cannot POST). Unknown fields and unknown SSE events are ignored.

export class ApiError extends Error {
  /**
   * @param {'rate_limited'|'busy'|'unavailable'|'bad_request'|'not_found'|'http'|'network'|'stream'} kind
   */
  constructor(kind, message = kind, { status = 0, retryAfter = null, code = '', requestId = '' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.retryAfter = retryAfter;
    this.code = code;
    this.requestId = requestId;
  }
}

function joinUrl(base, path) {
  return base.replace(/\/+$/, '') + path;
}

/** Seconds to wait, from a header or a JSON number. Anything odd → null. */
export function seconds(raw) {
  const s = Number.parseInt(raw, 10);
  return Number.isFinite(s) && s > 0 && s < 3600 ? s : null;
}

/** v3: X-Request-Id (exposed via CORS). Only a short, safe token is kept. */
function requestIdOf(res, body) {
  const raw = (res && res.headers && res.headers.get('X-Request-Id')) || (body && body.request_id) || '';
  return /^[A-Za-z0-9._:-]{1,64}$/.test(String(raw)) ? String(raw) : '';
}

async function errorFromResponse(res) {
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  const code = body && typeof body.error === 'string' ? body.error : '';
  const opt = { status: res.status, code, requestId: requestIdOf(res, body) };
  if (res.status === 429) {
    return new ApiError('rate_limited', 'rate_limited', { ...opt, retryAfter: seconds(res.headers.get('Retry-After')) });
  }
  if (res.status === 503 && (code === 'busy' || code === 'unavailable')) {
    return new ApiError(code, code, { ...opt, retryAfter: seconds(res.headers.get('Retry-After')) });
  }
  if (res.status === 400 || res.status === 422) {
    return new ApiError('bad_request', 'bad_request', opt);
  }
  if (res.status === 404 || res.status === 405) {
    return new ApiError('not_found', 'not_found', opt);
  }
  return new ApiError('http', `HTTP ${res.status}`, opt);
}

async function doFetch(url, init) {
  try {
    return await fetch(url, { ...init, credentials: 'omit', mode: 'cors', cache: 'no-store', referrerPolicy: 'strict-origin-when-cross-origin' });
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    throw new ApiError('network', 'network');
  }
}

async function getJSON(base, path, params, signal) {
  const qs = params ? `?${new URLSearchParams(clean(params))}` : '';
  const res = await doFetch(joinUrl(base, path + qs), { signal, headers: { Accept: 'application/json' } });
  if (!res.ok) throw await errorFromResponse(res);
  try {
    return await res.json();
  } catch {
    throw new ApiError('http', 'bad json');
  }
}

/** Drop empty / default values so v1 servers see v1-shaped requests. */
function clean(obj) {
  const out = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v === undefined || v === null || v === '') continue;
    out[k] = String(v);
  }
  return out;
}

export function create(base) {
  return {
    health: (signal) => getJSON(base, '/api/health', null, signal),
    meta: (signal) => getJSON(base, '/api/meta', null, signal),

    /**
     * v3 adds total / total_capped / offset / next_offset; v2 only has_more.
     * @returns {Promise<{results?:object[], groups?:object[], has_more?:boolean, total?:number, next_offset?:number|null}>}
     */
    async search({ q, k = 10, offset = 0, channel = 'all', from = '', to = '', sort = '', group = '' }, signal) {
      const body = await getJSON(base, '/api/search', {
        q, k, channel,
        offset: offset || '',
        from, to,
        sort: sort && sort !== 'relevance' ? sort : '',
        group: group && group !== 'none' ? group : '',
      }, signal);
      return body && typeof body === 'object' ? body : {};
    },

    answer: (id, signal) => getJSON(base, `/api/answers/${encodeURIComponent(id)}`, null, signal),
    /** v3: the whole conversation ending at this answer. v2 servers answer 404. */
    /** GET a shared conversation by its minted share id (never an answer id). */
    thread: (id, signal) => getJSON(base, `/api/threads/${encodeURIComponent(id)}`, null, signal),
    /**
     * Mint (idempotently) a share id for the conversation ending at answer_id:
     * {thread_id, turns}. 404 when the answer isn't stored or wasn't asked from
     * this browser (owner_key).
     */
    async createThread(answerId, signal) {
      const res = await doFetch(joinUrl(base, '/api/threads'), {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ answer_id: answerId, owner_key: ownerKey() }),
      });
      if (!res.ok) throw await errorFromResponse(res);
      let body;
      try { body = await res.json(); } catch { throw new ApiError('http', 'bad json'); }
      return body;
    },
    videos: ({ channel = 'all', from = '', to = '', q = '', sort = '', limit = 24, offset = 0 }, signal) =>
      getJSON(base, '/api/videos', { channel, from, to, q, sort, limit, offset: offset || '' }, signal),
    video: (id, signal) => getJSON(base, `/api/videos/${encodeURIComponent(id)}`, null, signal),
    moments: (id, { q, k = 5 }, signal) => getJSON(base, `/api/videos/${encodeURIComponent(id)}/moments`, { q, k }, signal),
    suggest: (q, signal) => getJSON(base, '/api/suggest', { q }, signal),

    /**
     * Streams an answer. Handlers: onMeta({answer_id, search_q}), onStatus(stage) (v3),
     * onSources(sources[]), onToken(text), onQuality({quality, flags}) (v3), onFollowups(questions[]),
     * onDone({answer_id, cached, took_ms, parent_id}).
     * Resolves when the stream ends; rejects with ApiError on HTTP or `event: error`.
     */
    async ask({ q, k = 8, channel = 'all', from = '', to = '', history = null }, handlers, signal) {
      const payload = { q, k, channel, owner_key: ownerKey() };
      if (from) payload.from = from;
      if (to) payload.to = to;
      if (Array.isArray(history) && history.length) payload.history = history;
      const res = await doFetch(joinUrl(base, '/api/ask'), {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw await errorFromResponse(res);
      if (!res.body) throw new ApiError('stream', 'no body');
      await consumeAsk(res.body, handlers);
    },

    // v4 "CEO와 대화" (persona chat). See docs/API.md v4.
    /** GET /api/personas → {total, offset, next_offset, has_more, personas: [Card]}. */
    personas: ({ q = '', kind = '', channel = '', sort = '', limit = 24, offset = 0 }, signal) =>
      getJSON(base, '/api/personas', {
        q, kind: kind && kind !== 'all' ? kind : '', channel: channel && channel !== 'all' ? channel : '',
        sort: sort && sort !== 'featured' ? sort : '', limit, offset: offset || '',
      }, signal),
    // v5 visual views. See docs/API.md v5.
    /** GET /api/viz/trends → {periods: [{id, videos}], terms: [{id, label, videos: [n per period], total}], default}. */
    vizTrends: ({ channel = 'all' } = {}, signal) =>
      getJSON(base, '/api/viz/trends', { channel: channel && channel !== 'all' ? channel : '' }, signal),
    /** GET /api/viz/trends/{term}/moments → {term, period, total, results: [Source]}. */
    vizMoments: (term, { period, channel = 'all', limit = 12 }, signal) =>
      getJSON(base, `/api/viz/trends/${encodeURIComponent(term)}/moments`, { period, channel: channel && channel !== 'all' ? channel : '', limit }, signal),
    /** GET /api/viz/map → {points: [{id, x, y, c, name, company, kind, ...}], clusters: [{id, label, n, x, y}]}. */
    vizMap: (signal) => getJSON(base, '/api/viz/map', null, signal),
    /** GET /api/viz/heat?q=&v=id,id → {dense, videos: {id: {duration, segs: [[start, end, score, chunk_id]]}}}. */
    vizDebates: (signal) => getJSON(base, '/api/viz/debates', null, signal),
    vizJourneys: (signal) => getJSON(base, '/api/viz/journeys', null, signal),
    vizNetwork: (signal) => getJSON(base, '/api/viz/network', null, signal),
    vizHeat: (q, videoIds, signal) => getJSON(base, '/api/viz/heat', { q, v: videoIds.join(',') }, signal),
    /** GET /api/personas/{id} → Card + profile (bio, beliefs, stories, quotes, starters, videos, disclaimer). */
    persona: (id, signal) => getJSON(base, `/api/personas/${encodeURIComponent(id)}`, null, signal),
    /**
     * POST /api/personas/{id}/ask: the same body and SSE protocol as /api/ask
     * (no channel / date filters); `meta` also carries persona_id.
     */
    async personaAsk(id, { q, k = 8, history = null }, handlers, signal) {
      const payload = { q, k, lang: currentLang(), owner_key: ownerKey() };
      if (Array.isArray(history) && history.length) payload.history = history;
      const res = await doFetch(joinUrl(base, `/api/personas/${encodeURIComponent(id)}/ask`), {
        method: 'POST',
        signal,
        headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) throw await errorFromResponse(res);
      if (!res.body) throw new ApiError('stream', 'no body');
      await consumeAsk(res.body, handlers);
    },
  };
}

/** The UI language, sent as a hint with persona questions (the server may ignore it). */
function currentLang() {
  return document.documentElement.lang === 'en' ? 'en' : 'ko';
}

/**
 * A per-browser key that marks the answers this browser asked for, so only the
 * original asker can mint a share link for the whole conversation. 128 random
 * bits, base64url. Kept in localStorage (memory only if storage is blocked);
 * clearing recent chats does not change it.
 */
const OWNER_KEY = 'eo-search.owner';
let ownerMemo = '';
export function ownerKey() {
  if (ownerMemo) return ownerMemo;
  try {
    const kept = localStorage.getItem(OWNER_KEY);
    if (kept && /^[A-Za-z0-9_-]{22,43}$/.test(kept)) { ownerMemo = kept; return kept; }
  } catch { /* storage blocked */ }
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  ownerMemo = btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  try { localStorage.setItem(OWNER_KEY, ownerMemo); } catch { /* memory only for this session */ }
  return ownerMemo;
}

/** Shared by the real client and the mock: dispatches SSE frames to handlers. */
export async function consumeAsk(stream, handlers) {
  let finished = false;
  await readSSE(stream, (event, data) => {
    let payload;
    try {
      payload = data ? JSON.parse(data) : {};
    } catch {
      return; // ignore malformed frames rather than killing the answer
    }
    if (!payload || typeof payload !== 'object') return;
    switch (event) {
      case 'status':
        if (handlers.onStatus && typeof payload.stage === 'string') handlers.onStatus(payload.stage);
        break;
      case 'meta':
        if (handlers.onMeta) handlers.onMeta(payload);
        break;
      case 'sources':
        handlers.onSources(Array.isArray(payload.sources) ? payload.sources : []);
        break;
      case 'token':
        if (typeof payload.t === 'string') handlers.onToken(payload.t);
        break;
      case 'quality':
        if (handlers.onQuality && typeof payload.quality === 'string') {
          handlers.onQuality({ quality: payload.quality, flags: Array.isArray(payload.flags) ? payload.flags.filter((f) => typeof f === 'string') : [] });
        }
        break;
      case 'followups':
        if (handlers.onFollowups && Array.isArray(payload.questions)) handlers.onFollowups(payload.questions);
        break;
      case 'done':
        finished = true;
        handlers.onDone(payload);
        break;
      case 'error': {
        const code = typeof payload.code === 'string' ? payload.code : '';
        const message = typeof payload.message === 'string' ? payload.message : 'stream error';
        const requestId = typeof payload.request_id === 'string' && /^[A-Za-z0-9._:-]{1,64}$/.test(payload.request_id) ? payload.request_id : '';
        // v3: the LLM queue is full. Same handling as an HTTP 503 busy.
        if (code === 'busy') throw new ApiError('busy', message, { code, retryAfter: seconds(payload.retry_after), requestId });
        throw new ApiError('stream', message, { code, requestId, retryAfter: seconds(payload.retry_after) });
      }
      default:
        break; // unknown events are ignored by contract
    }
  });
  // A stream that ends without `done` was cut short: the answer is not saved.
  if (!finished) throw new ApiError('stream', 'stream ended without done', { code: 'truncated' });
}

/**
 * Minimal spec-following SSE reader: handles \n, \r\n and \r line endings,
 * multi-line `data:`, comment lines, and frames split across chunks.
 */
export async function readSSE(stream, onEvent) {
  const reader = stream.getReader();
  const decoder = new TextDecoder('utf-8');
  let buf = '';
  let event = '';
  let data = [];

  const dispatch = () => {
    if (data.length) onEvent(event || 'message', data.join('\n'));
    event = '';
    data = [];
  };

  const processLine = (line) => {
    if (line === '') return dispatch();
    if (line.startsWith(':')) return undefined;
    const idx = line.indexOf(':');
    const field = idx === -1 ? line : line.slice(0, idx);
    let value = idx === -1 ? '' : line.slice(idx + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
    return undefined;
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      buf += done ? decoder.decode() : decoder.decode(value, { stream: true });
      // Split on any line ending; keep a trailing partial line (and a lone
      // trailing \r, which may be the first half of \r\n) for the next chunk.
      let m;
      const re = /\r\n|\r|\n/g;
      let start = 0;
      while ((m = re.exec(buf)) !== null) {
        if (m[0] === '\r' && m.index === buf.length - 1 && !done) break;
        processLine(buf.slice(start, m.index));
        start = re.lastIndex;
      }
      buf = buf.slice(start);
      if (done) {
        // Per spec, a final event without its blank line is discarded.
        break;
      }
    }
  } catch (err) {
    reader.cancel().catch(() => {});
    throw err;
  } finally {
    reader.releaseLock();
  }
}
