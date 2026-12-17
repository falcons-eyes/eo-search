// Client for the eo-search API (see docs/API.md, v1 + v2).
// /api/ask is POST + text/event-stream, so it is read with fetch + ReadableStream
// (EventSource cannot POST). Unknown fields and unknown SSE events are ignored.

export class ApiError extends Error {
  /**
   * @param {'rate_limited'|'bad_request'|'not_found'|'http'|'network'|'stream'} kind
   */
  constructor(kind, message = kind, { status = 0, retryAfter = null, code = '' } = {}) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.retryAfter = retryAfter;
    this.code = code;
  }
}

function joinUrl(base, path) {
  return base.replace(/\/+$/, '') + path;
}

function parseRetryAfter(res) {
  const raw = res.headers.get('Retry-After');
  if (!raw) return null;
  const s = Number.parseInt(raw, 10);
  return Number.isFinite(s) && s > 0 && s < 3600 ? s : null;
}

async function errorFromResponse(res) {
  if (res.status === 429) {
    return new ApiError('rate_limited', 'rate_limited', { status: 429, retryAfter: parseRetryAfter(res) });
  }
  if (res.status === 400 || res.status === 422) {
    return new ApiError('bad_request', 'bad_request', { status: res.status });
  }
  if (res.status === 404 || res.status === 405) {
    return new ApiError('not_found', 'not_found', { status: res.status });
  }
  return new ApiError('http', `HTTP ${res.status}`, { status: res.status });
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

    /** @returns {Promise<{results?:object[], groups?:object[], has_more?:boolean, took_ms?:number}>} */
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
    videos: ({ channel = 'all', from = '', to = '', q = '', sort = '', limit = 24, offset = 0 }, signal) =>
      getJSON(base, '/api/videos', { channel, from, to, q, sort, limit, offset: offset || '' }, signal),
    video: (id, signal) => getJSON(base, `/api/videos/${encodeURIComponent(id)}`, null, signal),
    moments: (id, { q, k = 5 }, signal) => getJSON(base, `/api/videos/${encodeURIComponent(id)}/moments`, { q, k }, signal),
    suggest: (q, signal) => getJSON(base, '/api/suggest', { q }, signal),

    /**
     * Streams an answer. Handlers: onMeta({answer_id, search_q}), onSources(sources[]),
     * onToken(text), onFollowups(questions[]), onDone({answer_id, cached, took_ms}).
     * Resolves when the stream ends; rejects with ApiError on HTTP or `event: error`.
     */
    async ask({ q, k = 8, channel = 'all', from = '', to = '', history = null }, handlers, signal) {
      const payload = { q, k, channel };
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
  };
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
      case 'meta':
        if (handlers.onMeta) handlers.onMeta(payload);
        break;
      case 'sources':
        handlers.onSources(Array.isArray(payload.sources) ? payload.sources : []);
        break;
      case 'token':
        if (typeof payload.t === 'string') handlers.onToken(payload.t);
        break;
      case 'followups':
        if (handlers.onFollowups && Array.isArray(payload.questions)) handlers.onFollowups(payload.questions);
        break;
      case 'done':
        finished = true;
        handlers.onDone(payload);
        break;
      case 'error':
        throw new ApiError('stream', typeof payload.message === 'string' ? payload.message : 'stream error', {
          code: typeof payload.code === 'string' ? payload.code : '',
        });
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
