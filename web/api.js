// Client for the eo-search API (see docs/API.md).
// /api/ask is POST + text/event-stream, so it is read with fetch + ReadableStream
// (EventSource cannot POST).

export class ApiError extends Error {
  /**
   * @param {'rate_limited'|'bad_request'|'http'|'network'|'stream'} kind
   */
  constructor(kind, message = kind, { status = 0, retryAfter = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.status = status;
    this.retryAfter = retryAfter;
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

export async function health(base, signal) {
  const res = await doFetch(joinUrl(base, '/api/health'), { signal, headers: { Accept: 'application/json' } });
  if (!res.ok) throw await errorFromResponse(res);
  return res.json();
}

export async function search(base, { q, k = 10, channel = 'all' }, signal) {
  const params = new URLSearchParams({ q, k: String(k), channel });
  const res = await doFetch(joinUrl(base, `/api/search?${params}`), { signal, headers: { Accept: 'application/json' } });
  if (!res.ok) throw await errorFromResponse(res);
  const body = await res.json();
  return Array.isArray(body && body.results) ? body.results : [];
}

/**
 * Streams an answer. Handlers: onSources(sources[]), onToken(text), onDone().
 * Resolves when the stream ends; rejects with ApiError on HTTP or `event: error`.
 */
export async function ask(base, { q, k = 8, channel = 'all' }, handlers, signal) {
  const res = await doFetch(joinUrl(base, '/api/ask'), {
    method: 'POST',
    signal,
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ q, k, channel }),
  });
  if (!res.ok) throw await errorFromResponse(res);
  if (!res.body) throw new ApiError('stream', 'no body');

  let finished = false;
  await readSSE(res.body, (event, data) => {
    let payload;
    try {
      payload = data ? JSON.parse(data) : {};
    } catch {
      return; // ignore malformed frames rather than killing the answer
    }
    switch (event) {
      case 'sources':
        handlers.onSources(Array.isArray(payload.sources) ? payload.sources : []);
        break;
      case 'token':
        if (typeof payload.t === 'string') handlers.onToken(payload.t);
        break;
      case 'done':
        finished = true;
        handlers.onDone();
        break;
      case 'error':
        throw new ApiError('stream', typeof payload.message === 'string' ? payload.message : 'stream error');
      default:
        break;
    }
  });
  if (!finished) handlers.onDone();
}

/**
 * Minimal spec-following SSE reader: handles \n, \r\n and \r line endings,
 * multi-line `data:`, comment lines, and frames split across chunks.
 * Exported for tests.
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
        if (buf) processLine(buf);
        dispatch();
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
