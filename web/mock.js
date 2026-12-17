// Mock backend for demo / local development (apiBase empty, or ?mock=1).
// EVERYTHING HERE IS INVENTED SAMPLE TEXT. None of it is taken from EO videos
// or transcripts. Video ids are obvious placeholders ("SAMPLE…"), not real videos.
//
// Handy test triggers (put the word anywhere in the query):
//   "429"   → rate-limited response
//   "error" / "오류" → server error
//   "empty" / "없음" → no results

import { ApiError } from './api.js';

const SAMPLE = [
  {
    video_id: 'SAMPLEvid01', channel: 'EO Korea', upload_date: '2021-03-04', start: 723.4, end: 781.0,
    title: '[샘플] 가상의 창업자 인터뷰 — 첫 고객 100명을 모은 방법',
    snippet: '(예시 문장) 처음에는 광고비가 없어서 동네 가게를 하나씩 직접 찾아갔다는 식의, 데모용으로 지어낸 발췌문입니다. 실제 인터뷰 내용이 아닙니다.',
    tags: ['고객', '첫', '100', '초기', '영업', 'customer'],
  },
  {
    video_id: 'SAMPLEvid02', channel: 'EO Korea', upload_date: '2022-07-19', start: 1310.0, end: 1372.5,
    title: '[샘플] 가상의 B2B 스타트업 — 영업 없이 계약을 따낸 이야기',
    snippet: '(예시 문장) 첫 계약은 아는 사람의 소개에서 나왔고, 그 고객이 다음 고객을 데려왔다는 흐름을 보여 주기 위한 가짜 텍스트입니다.',
    tags: ['고객', '계약', '영업', 'b2b', '소개'],
  },
  {
    video_id: 'SAMPLEvid03', channel: 'EO Korea', upload_date: '2020-11-02', start: 95.0, end: 152.8,
    title: '[샘플] 가상의 공동창업자 대담 — 지분과 역할을 나누는 법',
    snippet: '(예시 문장) 역할을 문서로 먼저 정하고 매주 서로에게 솔직한 피드백을 주기로 했다는, 화면 구성을 보여 주려고 꾸며 낸 내용입니다.',
    tags: ['공동창업자', '갈등', '지분', '역할', '팀'],
  },
  {
    video_id: 'SAMPLEvid04', channel: 'EO Korea', upload_date: '2023-02-14', start: 2045.2, end: 2101.0,
    title: '[샘플] 가상의 커머스 창업자 — 세 번의 피벗 끝에 찾은 시장',
    snippet: '(예시 문장) 지표가 석 달 연속 제자리일 때 방향을 바꾸기로 했다는 예시입니다. 실존 인물이나 회사와 관계없는 데모용 문장입니다.',
    tags: ['피벗', '시장', '지표', '전환', '결정'],
  },
  {
    video_id: 'SAMPLEvid05', channel: 'EO Korea', upload_date: '2019-09-30', start: 3605.0, end: 3668.0,
    title: '[샘플] 가상의 투자 유치기 — 시드 라운드에서 거절당한 서른 번',
    snippet: '(예시 문장) 거절 사유를 표로 정리해 다음 미팅 자료를 고쳤다는, 출처 카드의 모양을 보여 주기 위한 지어낸 발췌문입니다.',
    tags: ['투자', '시드', '라운드', '유치', '거절', '첫'],
  },
  {
    video_id: 'SAMPLEvid06', channel: 'EO', upload_date: '2023-05-08', start: 418.0, end: 476.3,
    title: '[Sample] A fictional founder on finding the first paying users',
    snippet: '(Sample text) A made-up excerpt about emailing fifty small shops by hand before writing any code. Invented for the demo; not from a real interview.',
    tags: ['customer', 'customers', 'first', 'users', 'paying', '고객'],
  },
  {
    video_id: 'SAMPLEvid07', channel: 'EO', upload_date: '2024-01-22', start: 1502.0, end: 1559.9,
    title: '[Sample] An imaginary SaaS story: when the metrics said pivot',
    snippet: '(Sample text) An invented passage about watching retention flatten for a quarter and deciding to change direction. Placeholder copy only.',
    tags: ['pivot', 'metrics', 'retention', 'direction', '피벗'],
  },
  {
    video_id: 'SAMPLEvid08', channel: 'EO', upload_date: '2022-10-11', start: 64.0, end: 120.0,
    title: '[Sample] A fictional CTO on hiring the first five engineers',
    snippet: '(Sample text) A made-up line about hiring for curiosity over credentials and running paid trial projects. Demo filler, not a transcript.',
    tags: ['hire', 'hiring', 'engineers', 'team', 'first', '채용'],
  },
  {
    video_id: 'SAMPLEvid09', channel: 'EO', upload_date: '2021-06-17', start: 2710.5, end: 2766.0,
    title: '[Sample] An invented fundraising post-mortem',
    snippet: '(Sample text) A fabricated excerpt about raising too early and spending months on decks instead of customers. For layout testing only.',
    tags: ['fundraise', 'fundraising', 'investors', 'raise', 'wrong', 'mistakes', '투자'],
  },
];

const ANSWER_KO = `샘플 모드에서 보여 주는 **예시 답변**입니다. 아래 내용은 모두 데모용으로 지어낸 것입니다.

가상의 창업자들은 대체로 세 갈래로 첫 고객을 모았다고 꾸며 두었습니다.

- **직접 찾아가기**: 광고 없이 잠재 고객을 한 명씩 만났다는 예시 [1]
- **소개의 연쇄**: 첫 고객이 다음 고객을 소개하는 흐름 [2]
- **거절에서 배우기**: 거절 사유를 정리해 제안을 고쳐 나갔다는 이야기 [5]

영어 채널의 샘플 카드에도 비슷한 예시를 넣어 두었습니다 [6]. 번호를 누르면 해당 출처 카드로 이동하고, 카드를 누르면 그 구간부터 재생됩니다.`;

const ANSWER_EN = `This is a **sample answer** shown in mock mode. Everything below is invented for the demo.

The fictional founders in the sample data found early users in three ways:

1. **Going door to door**: reaching out by hand before building much [6]
2. **Referral chains**: the first customer introducing the next one [2]
3. **Learning from rejection**: logging every "no" and fixing the pitch [9]

A sample card about pivoting is included as well [7]. Tap a number to jump to its source card; tap a card to play from that moment.`;

const sleep = (ms, signal) => new Promise((resolve, reject) => {
  const id = setTimeout(resolve, ms);
  if (signal) {
    signal.addEventListener('abort', () => {
      clearTimeout(id);
      reject(new DOMException('Aborted', 'AbortError'));
    }, { once: true });
  }
});

function toSource(s, n) {
  return {
    n,
    video_id: s.video_id,
    channel: s.channel,
    title: s.title,
    upload_date: s.upload_date,
    start: s.start,
    end: s.end,
    url: `https://www.youtube.com/watch?v=${s.video_id}&t=${Math.floor(s.start)}s`,
    snippet: s.snippet,
  };
}

function triggers(q) {
  const low = q.toLowerCase();
  if (low.includes('429')) throw new ApiError('rate_limited', 'rate_limited', { status: 429, retryAfter: 30 });
  if (low.includes('error') || q.includes('오류')) throw new ApiError('http', 'HTTP 500', { status: 500 });
  return low.includes('empty') || q.includes('없음');
}

function rank(q, k, channel) {
  const words = q.toLowerCase().split(/[\s?.,!]+/).filter((w) => w.length > 1);
  const pool = SAMPLE.filter((s) => channel === 'all' || (channel === 'ko' ? s.channel === 'EO Korea' : s.channel === 'EO'));
  const scored = pool.map((s, i) => {
    const hay = (s.tags.join(' ') + ' ' + s.title).toLowerCase();
    const score = words.reduce((acc, w) => acc + (hay.includes(w) ? 2 : 0) + (s.tags.some((t) => w.includes(t)) ? 1 : 0), 0);
    return { s, score, i };
  });
  scored.sort((a, b) => b.score - a.score || a.i - b.i);
  return scored.slice(0, k).map((x) => x.s);
}

export async function mockHealth() {
  return { ok: true, videos: SAMPLE.length, chunks: SAMPLE.length * 12 };
}

export async function mockSearch({ q, k = 10, channel = 'all' }, signal) {
  await sleep(450, signal);
  if (triggers(q)) return [];
  return rank(q, k, channel).map(toSource);
}

export async function mockAsk({ q, k = 8, channel = 'all' }, handlers, signal) {
  await sleep(500, signal);
  if (triggers(q)) {
    handlers.onSources([]);
    handlers.onDone();
    return;
  }
  // Keep the fixed sample order so the canned answer's [n] line up.
  const pool = SAMPLE.filter((s) => channel === 'all' || (channel === 'ko' ? s.channel === 'EO Korea' : s.channel === 'EO'));
  const sources = (channel === 'all' ? SAMPLE : pool).slice(0, Math.min(k, 9)).map((s, i) => toSource(s, i + 1));
  handlers.onSources(sources);
  await sleep(350, signal);

  const korean = /[가-힣]/.test(q);
  let answer = korean ? ANSWER_KO : ANSWER_EN;
  // Drop citations that point past the returned sources (e.g. channel filter).
  answer = answer.replace(/\s*\[(\d+)\]/g, (m, n) => (Number(n) <= sources.length ? m : ''));

  const chunks = answer.match(/[\s\S]{1,3}/g) || [];
  for (const c of chunks) {
    handlers.onToken(c);
    await sleep(18, signal);
  }
  handlers.onDone();
}
