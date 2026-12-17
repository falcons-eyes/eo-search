// Mock backend for demo / local development (apiBase empty, ?mock=1, or ?mock=v1).
// EVERYTHING HERE IS INVENTED SAMPLE TEXT. None of it is taken from EO videos
// or transcripts. Video ids are obvious placeholders ("SAMPLE…"), not real videos.
// People and companies named here are fictional.
//
// ?mock=v1 imitates the current v1 server: /api/meta, /api/videos*, /api/answers,
// /api/suggest return 404, search ignores the v2 parameters, and /api/ask sends
// only `sources` / `token` / `done`.
//
// Handy test triggers (put the word anywhere in the query):
//   "429"            → rate-limited response
//   "error" / "오류"  → server error
//   "empty" / "없음"  → no results
//   "llm"            → sources arrive, then the stream fails with llm_unavailable
//   "nolink" / "공유불가" → answered, but done.answer_id is null (not saved, e.g. verbatim copy)
//   "cut" / "끊김"    → the stream stops mid-answer without a `done` event
//   "slow" / "천천히" → tokens arrive slowly (for testing actions during streaming)
//
// v2 follow-ups send history as [{answer_id}]; the mock looks the ids up in its
// answer store, like the server. Legacy {q, a} history is accepted too, and then
// (as on the server) the answer is not saved: answer_id is null.

import { ApiError, consumeAsk } from './api.js';

const KO = 'EO Korea';
const EN = 'EO';

// [channel, date, duration (s), title, tags]
const VIDEOS = [
  [KO, '2026-12-09', 1834, '[샘플] 가상의 창업자 인터뷰 — 첫 고객 100명을 모은 방법', ['고객', '첫', '100', '초기', '영업', 'customer']],
  [KO, '2026-11-27', 2411, '[샘플] 가상의 B2B 스타트업 — 영업 없이 계약을 따낸 이야기', ['고객', '계약', '영업', 'b2b', '소개']],
  [KO, '2026-11-12', 1490, '[샘플] 가상의 공동창업자 대담 — 지분과 역할을 나누는 법', ['공동창업자', '갈등', '지분', '역할', '팀']],
  [KO, '2026-10-30', 2733, '[샘플] 가상의 커머스 창업자 — 세 번의 피벗 끝에 찾은 시장', ['피벗', '시장', '지표', '전환', '결정']],
  [KO, '2026-10-02', 3980, '[샘플] 가상의 투자 유치기 — 시드 라운드에서 거절당한 서른 번', ['투자', '시드', '라운드', '유치', '거절', '첫']],
  [EN, '2026-12-11', 1288, '[Sample] A fictional founder on finding the first paying users', ['customer', 'customers', 'first', 'users', 'paying', '고객']],
  [EN, '2026-11-20', 1902, '[Sample] An imaginary SaaS story: when the metrics said pivot', ['pivot', 'metrics', 'retention', 'direction', '피벗']],
  [EN, '2026-10-18', 1164, '[Sample] A fictional CTO on hiring the first five engineers', ['hire', 'hiring', 'engineers', 'team', 'first', '채용']],
  [EN, '2026-09-25', 3012, '[Sample] An invented fundraising post-mortem', ['fundraise', 'fundraising', 'investors', 'raise', 'wrong', 'mistakes', '투자']],
  [KO, '2026-09-14', 2105, '[샘플] 가상의 핀테크 대표 — 규제 앞에서 버틴 2년', ['규제', '핀테크', '버티기', '인허가', '정부']],
  [KO, '2026-08-21', 1677, '[샘플] 가상의 푸드테크 — 첫 매장을 닫던 날', ['실패', '매장', '폐업', '푸드', '다시']],
  [KO, '2026-07-30', 2244, '[샘플] 가상의 HR 스타트업 — 첫 채용 열 명의 기준', ['채용', '인재', '첫', '문화', '팀', 'hire']],
  [EN, '2026-08-05', 1420, '[Sample] A made-up marketplace: solving the chicken-and-egg problem', ['marketplace', 'supply', 'demand', 'growth', 'first']],
  [KO, '2026-06-18', 1950, '[샘플] 가상의 에듀테크 — 학부모를 설득한 첫 수업', ['교육', '설득', '고객', '첫', '신뢰']],
  [KO, '2025-12-03', 2580, '[샘플] 가상의 모빌리티 창업자 — 시리즈 A 직전의 6개월', ['투자', '시리즈', '런웨이', '자금', '위기']],
  [EN, '2025-11-14', 2210, '[Sample] An invented climate startup on selling to enterprises', ['enterprise', 'sales', 'b2b', 'contract', 'customers']],
  [KO, '2025-09-09', 1733, '[샘플] 가상의 뷰티 브랜드 — 광고비 없이 만든 첫 히트 상품', ['마케팅', '브랜드', '광고', '바이럴', '고객']],
  [KO, '2025-05-22', 2890, '[샘플] 가상의 게임 스튜디오 — 출시 연기를 결정한 회의', ['결정', '출시', '연기', '팀', '품질']],
  [EN, '2025-03-30', 1612, '[Sample] A fictional founder on burnout and stepping back', ['burnout', 'founder', 'health', 'ceo', 'stress']],
  [KO, '2024-11-05', 2367, '[샘플] 가상의 로보틱스 창업자 — 연구실에서 회사로', ['연구', '기술', '창업', '첫', '고객']],
  [KO, '2024-06-12', 1544, '[샘플] 가상의 SaaS 대표 — 가격을 세 배 올린 이유', ['가격', '매출', '고객', '결정', 'saas']],
  [EN, '2024-02-08', 1980, '[Sample] An imaginary consumer app: from zero to the first million users', ['growth', 'users', 'viral', 'first', 'marketing']],
  [KO, '2023-08-17', 2122, '[샘플] 가상의 물류 스타트업 — 공동창업자가 떠난 뒤', ['공동창업자', '갈등', '이별', '팀', '위기']],
  [KO, '2022-04-26', 1866, '[샘플] 가상의 헬스케어 — 병원 영업 1년의 기록', ['영업', '병원', 'b2b', '고객', '계약']],
  [EN, '2022-10-11', 1733, '[Sample] A fictional founder on board meetings that went wrong', ['board', 'investors', 'governance', 'mistakes', 'wrong']],
  [KO, '2021-03-04', 2455, '[샘플] 가상의 프롭테크 — 첫 투자자를 만난 카페', ['투자', '첫', '엔젤', '유치', '미팅']],
  [KO, '2019-09-30', 1712, '[샘플] 가상의 여행 스타트업 — 위기 때 줄인 것과 지킨 것', ['위기', '비용', '구조조정', '결정', '팀']],
  [KO, '2017-09-14', 1402, '[샘플] 가상의 1세대 창업자 — 처음 회사를 세우던 해', ['창업', '첫', '시작', '초기', '공동창업자']],
].map(([channel, upload_date, duration, title, tags], i) => {
  const video_id = `SAMPLEvid${String(i + 1).padStart(2, '0')}`;
  return { video_id, channel, upload_date, duration, title, tags, url: `https://www.youtube.com/watch?v=${video_id}` };
});

const PHRASES_KO = [
  '데모용으로 지어낸 발췌문입니다. 실제 인터뷰 내용이 아닙니다.',
  '화면 구성을 보여 주려고 꾸며 낸 문장이며 실존 인물과 관계없습니다.',
  '출처 카드의 모양을 확인하기 위한 가짜 텍스트입니다.',
  '검색 결과가 어떻게 보이는지 보여 주는 샘플 문장입니다.',
];
const PHRASES_EN = [
  'Invented for the demo; not from a real interview.',
  'Placeholder copy only, unrelated to any real person.',
  'Made-up text to show how a source card looks.',
  'Sample sentence for layout testing, not a transcript.',
];

// Moments: 4 per video, spread across the runtime.
const MOMENTS = [];
VIDEOS.forEach((v, vi) => {
  const ko = v.channel === KO;
  for (let j = 0; j < 4; j += 1) {
    const start = Math.round((v.duration * (0.08 + j * 0.23 + ((vi * 7) % 10) / 100)) * 10) / 10;
    const tag = v.tags[j % v.tags.length];
    const snippet = ko
      ? `(예시 문장) ‘${tag}’에 관해 가상의 창업자가 이야기하는 장면이라고 가정한 문장입니다. ${PHRASES_KO[(vi + j) % 4]}`
      : `(Sample text) Imagine a fictional founder talking about “${tag}” here. ${PHRASES_EN[(vi + j) % 4]}`;
    MOMENTS.push({ v, j, chunk_id: `${v.video_id}:${j}`, start, end: start + 55 + ((vi + j) % 4) * 6, snippet, tags: v.tags });
  }
});

// The canned answers cite these moments in this order, so [n] lines up.
const ANSWER_ORDER = [0, 1, 2, 3, 4, 5, 6, 7, 8].map((vi) => MOMENTS[vi * 4 + 1]);

const ANSWER_KO = `샘플 모드에서 보여 주는 **예시 답변**입니다. 아래 내용은 모두 데모용으로 지어낸 것입니다.

가상의 창업자들은 대체로 세 갈래로 첫 고객을 모았다고 꾸며 두었습니다.

- **직접 찾아가기**: 광고 없이 잠재 고객을 한 명씩 만났다는 예시 [1]
- **소개의 연쇄**: 첫 고객이 다음 고객을 소개하는 흐름 [2]
- **거절에서 배우기**: 거절 사유를 정리해 제안을 고쳐 나갔다는 이야기 [5]

영어 채널의 샘플 장면에도 비슷한 예시를 넣어 두었습니다 [6, 7]. 번호를 누르면 오른쪽 재생기에서 그 장면이 재생됩니다.`;

const ANSWER_EN = `This is a **sample answer** shown in mock mode. Everything below is invented for the demo.

The fictional founders in the sample data found early users in three ways:

1. **Going door to door**: reaching out by hand before building much [6]
2. **Referral chains**: the first customer introducing the next one [2]
3. **Learning from rejection**: logging every "no" and fixing the pitch [9]

A sample moment about pivoting is included as well [7]. Select a number to play that moment in the player.`;

const FOLLOW_KO = `이어지는 질문에 대한 **예시 답변**입니다. 이전 대화를 참고해 검색어를 바꿔 찾은 것처럼 꾸몄습니다.

- 가상의 공동창업자 대담에서는 역할을 먼저 문서로 정했다는 장면을 넣어 두었습니다 [1]
- 피벗을 고민하던 시기의 예시 장면도 함께 보여 줍니다 [2]

모든 문장은 지어낸 것이며 실제 인터뷰와 관계없습니다 [3].`;

const FOLLOW_EN = `A **sample follow-up answer**. It pretends the question was rewritten using the previous turn.

- A fictional co-founder conversation about writing down roles first [1]
- An invented moment from a period of considering a pivot [2]

Everything here is made up and unrelated to real interviews [3].`;

const FOLLOWUPS_KO = ['초기 고객에게 가격은 어떻게 제안했나요?', '소개를 늘리기 위해 무엇을 했나요?', '거절 사유는 어떻게 기록했나요?'];
const FOLLOWUPS_EN = ['How did they price for the first customers?', 'What did they do to get more referrals?', 'How did they track the reasons for rejection?'];

// Names of (fictional) people and companies, as GET /api/suggest type "name".
const SUGGEST_NAMES = [
  { type: 'name', text: '김샘플', videos: 3 },
  { type: 'name', text: 'Alex Sample', videos: 2 },
  { type: 'name', text: '샘플랩스', videos: 4 },
  { type: 'name', text: '데모커머스', videos: 1 },
  { type: 'name', text: 'Placeholder Inc.', videos: 2 },
];

const sleep = (ms, signal) => new Promise((resolve, reject) => {
  if (signal && signal.aborted) { reject(new DOMException('Aborted', 'AbortError')); return; }
  const id = setTimeout(resolve, ms);
  if (signal) {
    signal.addEventListener('abort', () => {
      clearTimeout(id);
      reject(new DOMException('Aborted', 'AbortError'));
    }, { once: true });
  }
});

const videoOf = (v) => ({ video_id: v.video_id, title: v.title, channel: v.channel, upload_date: v.upload_date, duration: v.duration, url: v.url });

function toSource(m, n, v1) {
  const s = {
    n,
    video_id: m.v.video_id,
    channel: m.v.channel,
    title: m.v.title,
    upload_date: m.v.upload_date,
    start: m.start,
    end: m.end,
    url: `https://www.youtube.com/watch?v=${m.v.video_id}&t=${Math.floor(m.start)}s`,
    snippet: m.snippet,
  };
  if (!v1) {
    s.chunk_id = m.chunk_id;
    s.duration = m.v.duration;
  }
  return s;
}

function triggers(q) {
  const low = q.toLowerCase();
  if (low.includes('429')) throw new ApiError('rate_limited', 'rate_limited', { status: 429, retryAfter: 30 });
  if (low.includes('error') || q.includes('오류')) throw new ApiError('http', 'HTTP 500', { status: 500 });
  return low.includes('empty') || q.includes('없음');
}

const lowEdge = (d) => (String(d).length === 4 ? `${d}-01-01` : String(d));
const highEdge = (d) => (String(d).length === 4 ? `${d}-12-31` : String(d));
function inRange(v, { channel = 'all', from = '', to = '' }) {
  if (channel === 'ko' && v.channel !== KO) return false;
  if (channel === 'en' && v.channel !== EN) return false;
  if (from && v.upload_date < lowEdge(from)) return false;
  if (to && v.upload_date > highEdge(to)) return false;
  return true;
}

function score(q, m) {
  const words = q.toLowerCase().split(/[\s?.,!]+/).filter((w) => w.length > 1);
  const hay = `${m.tags.join(' ')} ${m.v.title}`.toLowerCase();
  return words.reduce((acc, w) => acc + (hay.includes(w) ? 2 : 0) + (m.tags.some((tg) => w.includes(tg)) ? 1 : 0), 0) + (m.j === 1 ? 0.5 : 0);
}

function rank(q, filters) {
  const pool = MOMENTS.filter((m) => inRange(m.v, filters));
  return pool
    .map((m, i) => ({ m, s: score(q, m), i }))
    .sort((a, b) => b.s - a.s || a.i - b.i)
    .map((x) => x.m);
}

function notFound() {
  return new ApiError('not_found', 'not_found', { status: 404 });
}

// ---------------------------------------------------------------------------
// Answer store (so ?a=<id> permalinks work in the demo, even after reload).
// ---------------------------------------------------------------------------
const STORE_KEY = 'eo-search.mock-answers';
function loadStore() {
  try { return JSON.parse(sessionStorage.getItem(STORE_KEY) || '{}') || {}; } catch { return {}; }
}
function saveAnswer(rec) {
  try {
    const all = loadStore();
    all[rec.answer_id] = rec;
    const keys = Object.keys(all);
    while (keys.length > 20) delete all[keys.shift()];
    sessionStorage.setItem(STORE_KEY, JSON.stringify(all));
  } catch { /* storage may be blocked */ }
}
function newId() {
  const abc = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789';
  let s = 'mock';
  for (let i = 0; i < 8; i += 1) s += abc[Math.floor(Math.random() * abc.length)];
  return s;
}

// ---------------------------------------------------------------------------
// SSE stream builder: the mock speaks real SSE so the same parser is exercised.
// ---------------------------------------------------------------------------
function sseStream(script, signal) {
  const enc = new TextEncoder();
  return new ReadableStream({
    async start(ctrl) {
      try {
        for (const step of script) {
          if (step.wait) await sleep(step.wait, signal);
          if (step.raw) ctrl.enqueue(enc.encode(step.raw));
          else ctrl.enqueue(enc.encode(`event: ${step.event}\ndata: ${JSON.stringify(step.data)}\n\n`));
        }
        ctrl.close();
      } catch (err) {
        ctrl.error(err);
      }
    },
  });
}

export function createMock({ v1 = false } = {}) {
  return {
    async health() {
      await sleep(120);
      return { ok: true, videos: VIDEOS.length, chunks: MOMENTS.length };
    },

    async meta() {
      await sleep(150);
      if (v1) throw notFound();
      const ch = (code, name) => {
        const list = VIDEOS.filter((v) => v.channel === name).map((v) => v.upload_date).sort();
        return { code, name, videos: list.length, first: list[0], last: list[list.length - 1] };
      };
      return {
        videos: VIDEOS.length,
        chunks: MOMENTS.length,
        channels: [ch('ko', KO), ch('en', EN)],
        indexed_at: '2026-12-17T02:00:00Z',
        features: { rerank: true, followups: true, share: true, history: true },
      };
    },

    async search({ q, k = 10, offset = 0, channel = 'all', from = '', to = '', sort = 'relevance', group = 'none' }, signal) {
      await sleep(420, signal);
      if (!v1 && (offset < 0 || offset > 50 || k < 1 || k > 30)) throw new ApiError('bad_request', 'offset 0-50, k 1-30', { status: 422 });
      if (triggers(q)) return v1 ? { results: [] } : { q, took_ms: 12, has_more: false, results: [] };
      if (v1) {
        return { results: rank(q, { channel }).slice(0, k).map((m, i) => toSource(m, i + 1, true)) };
      }
      let ranked = rank(q, { channel, from, to });
      const dated = sort === 'newest' || sort === 'oldest';
      if (dated) {
        // Like the server: date order only within the top 60 by relevance.
        ranked = ranked.slice(0, 60).sort((a, b) => (sort === 'newest' ? -1 : 1) * a.v.upload_date.localeCompare(b.v.upload_date));
      }
      if (group === 'video') {
        const groups = [];
        const byId = new Map();
        for (const m of ranked) {
          let g = byId.get(m.v.video_id);
          if (!g) {
            g = { video: videoOf(m.v), moments: [] };
            byId.set(m.v.video_id, g);
            groups.push(g);
          }
          if (g.moments.length < 3) g.moments.push(m);
        }
        const page = groups.slice(offset, offset + k);
        let n = 0;
        return {
          q, took_ms: 31, has_more: offset + k < groups.length && offset + k <= 50,
          groups: page.map((g) => ({ video: g.video, moments: g.moments.map((m) => toSource(m, (n += 1), false)) })),
        };
      }
      const page = ranked.slice(offset, offset + k);
      const more = offset + k < ranked.length && offset + k <= 50 && !(dated && offset + k > 60);
      return { q, took_ms: 24, has_more: more, results: page.map((m, i) => toSource(m, offset + i + 1, false)) };
    },

    async ask({ q, k = 8, channel = 'all', from = '', to = '', history = null }, handlers, signal) {
      await sleep(380, signal);
      const empty = triggers(q);
      const low = q.toLowerCase();
      const korean = /[가-힣]/.test(q);
      // History: v2 sends [{answer_id}] (looked up in the store); {q, a} is the legacy form.
      const hist = !v1 && Array.isArray(history) ? history.slice(-2) : [];
      const legacy = hist.some((h) => h && typeof h.a === 'string');
      const store = loadStore();
      const prev = hist.map((h) => (h && typeof h.answer_id === 'string' ? store[h.answer_id] : h && typeof h.q === 'string' ? h : null)).filter(Boolean);
      const follow = prev.length > 0;
      const searchQ = follow ? `${prev[prev.length - 1].q} → ${q}`.slice(0, 200) : q;

      let pool;
      if (follow) {
        pool = rank(searchQ, { channel, from, to }).filter((m) => m.j !== 1).slice(0, Math.min(k, 3));
      } else {
        pool = ANSWER_ORDER.filter((m) => inRange(m.v, v1 ? { channel } : { channel, from, to })).slice(0, Math.min(k, 9));
      }
      const sources = empty ? [] : pool.map((m, i) => toSource(m, i + 1, v1));

      let answer = '';
      if (!empty) {
        answer = follow ? (korean ? FOLLOW_KO : FOLLOW_EN) : (korean ? ANSWER_KO : ANSWER_EN);
        // Drop citations that point past the returned sources (e.g. filters).
        answer = answer.replace(/\s*\[(\d+)(?:,\s*(\d+))?\]/g, (m, x, y) => {
          const ok = (n) => !n || Number(n) <= sources.length;
          return ok(x) && ok(y) ? m : '';
        });
      }
      const followups = korean ? FOLLOWUPS_KO : FOLLOWUPS_EN;
      // Saved (and shareable) only with sources, without a verbatim copy, and without legacy history.
      const unsaved = empty || !sources.length || legacy || low.includes('nolink') || q.includes('공유불가');
      const provisional = newId();
      const answer_id = unsaved ? null : provisional;
      const cut = low.includes('cut') || q.includes('끊김');
      const slow = low.includes('slow') || q.includes('천천히');

      const script = [];
      if (!v1) script.push({ event: 'meta', data: { answer_id: legacy ? null : provisional, search_q: searchQ } });
      script.push({ event: 'sources', data: { sources } });
      script.push({ raw: ': keep-alive comment\n\n' });
      script.push({ event: 'x-debug', data: { note: 'unknown events must be ignored' } });
      if (low.includes('llm')) {
        script.push({ wait: 500, event: 'error', data: { code: 'llm_unavailable', message: 'LLM unavailable (sample)' } });
      } else {
        await sleep(0);
        let chunks = answer.match(/[\s\S]{1,3}/g) || [];
        if (cut) chunks = chunks.slice(0, Math.ceil(chunks.length / 3));
        chunks.forEach((c, i) => script.push({ wait: i === 0 ? 320 : slow ? 70 : 16, event: 'token', data: { t: c } }));
        if (cut) {
          // A final frame with no blank line after it: the reader must drop it.
          script.push({ wait: 60, raw: 'event: done\ndata: {"answer_id": null}' });
        } else {
          if (!v1 && !empty && sources.length) script.push({ wait: 240, event: 'followups', data: { questions: followups } });
          script.push({ event: 'done', data: v1 ? {} : { answer_id, cached: false, took_ms: 2310 } });
          if (answer_id) {
            saveAnswer({
              answer_id, q, channel, from: from || null, to: to || null,
              created_at: new Date().toISOString(), answer, sources, followups,
            });
          }
        }
      }
      await consumeAsk(sseStream(script, signal), handlers);
    },

    async answer(id, signal) {
      await sleep(260, signal);
      if (v1) throw notFound();
      const rec = loadStore()[id];
      if (rec) return rec;
      if (/^mock[A-Za-z0-9]{6,12}$/.test(id)) {
        // A mock link opened in another browser: rebuild a canned answer.
        const sources = ANSWER_ORDER.map((m, i) => toSource(m, i + 1, false));
        return {
          answer_id: id, q: '첫 고객 100명은 어떻게 모았나요?', channel: 'all', from: null, to: null,
          created_at: '2026-12-17T03:00:00Z', answer: ANSWER_KO, sources, followups: FOLLOWUPS_KO,
        };
      }
      throw notFound();
    },

    async videos({ channel = 'all', from = '', to = '', q = '', sort = 'newest', limit = 24, offset = 0 }, signal) {
      await sleep(240, signal);
      if (v1) throw notFound();
      const needle = String(q || '').toLowerCase();
      const list = VIDEOS.filter((v) => inRange(v, { channel, from, to }) && (!needle || v.title.toLowerCase().includes(needle)))
        .sort((a, b) => (sort === 'oldest' ? 1 : -1) * a.upload_date.localeCompare(b.upload_date));
      return { total: list.length, items: list.slice(offset, offset + limit).map(videoOf) };
    },

    async video(id, signal) {
      await sleep(160, signal);
      if (v1) throw notFound();
      const v = VIDEOS.find((x) => x.video_id === id);
      if (!v) throw notFound();
      return { video: videoOf(v), chunks: 14 + (v.duration % 9) };
    },

    async moments(id, { q, k = 5 }, signal) {
      await sleep(380, signal);
      if (v1) throw notFound();
      const v = VIDEOS.find((x) => x.video_id === id);
      if (!v) throw notFound();
      if (triggers(q)) return { video: videoOf(v), results: [] };
      const list = MOMENTS.filter((m) => m.v === v)
        .map((m) => ({ m, s: score(q, m) }))
        .sort((a, b) => b.s - a.s || a.m.start - b.m.start)
        .slice(0, k)
        .map((x, i) => toSource(x.m, i + 1, false));
      return { video: videoOf(v), results: list };
    },

    async suggest(q, signal) {
      await sleep(90, signal);
      if (v1) throw notFound();
      const needle = String(q || '').trim().toLowerCase();
      if (!needle) return { q, suggestions: [] };
      const words = needle.split(/\s+/).filter((w) => w.length > 1);
      const hit = (text) => text.toLowerCase().includes(needle) || words.some((w) => text.toLowerCase().includes(w));
      const vids = VIDEOS.filter((v) => hit(v.title) || v.tags.some((tg) => tg.toLowerCase().startsWith(needle)))
        .slice(0, 5)
        .map((v) => ({ type: 'video', text: v.title, video_id: v.video_id }));
      const names = SUGGEST_NAMES.filter((s) => hit(s.text)).slice(0, 3);
      return { q, suggestions: [...names, ...vids].slice(0, 8) };
    },
  };
}
