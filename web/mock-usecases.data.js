// Stub for the "둘러보기" catalog, used in sample mode (?mock=1) and as a
// schema reference. Same shape as web/usecases.data.js (owned by the content
// curator). EVERYTHING HERE IS INVENTED SAMPLE TEXT; the numbers are made up
// for the demo and are not counts from the real index.

export const VERIFIED_AT = '2026-12-17';

export const CATEGORIES = [
  { id: 'pick', emoji: '⭐', ko: '추천', en: 'Picks' },
  { id: 'early', emoji: '🌱', ko: '창업 초기', en: 'Early stage' },
  { id: 'invest', emoji: '💰', ko: '투자·VC', en: 'Fundraising' },
  { id: 'team', emoji: '🤝', ko: '팀·채용', en: 'Team & hiring' },
];

export const SECTIONS = [
  { id: 'start', ko: '처음이라면 이렇게 물어보세요', en: 'Try asking', items: ['first-customers', 'first-pivot', 'seed-rejections', 'cofounder-split'] },
  { id: 'browse', ko: '장면과 영상으로 둘러보기', en: 'Browse moments and videos', items: ['search-hiring', 'videos-ko-2026', 'videos-en'] },
];

export const USECASES = [
  {
    id: 'first-customers', categories: ['pick', 'early'], emoji: '🧭',
    title: { ko: '첫 고객을 모은 방법을 찾아 드릴게요.', en: 'I’ll find how founders got their first customers.' },
    desc: { ko: '[샘플] 광고 없이 첫 고객을 만난 장면을 모아 답해 드려요.', en: '[Sample] An answer built from moments about landing early users.' },
    mode: 'ask',
    prompt: { ko: '첫 고객 100명은 어떻게 모았나요?', en: 'How did founders find their first customers?' },
    filters: { channel: 'all' },
    stat: { videos: 7, moments: 23 },
  },
  {
    id: 'first-pivot', categories: ['pick', 'early'], emoji: '🔀',
    title: { ko: '피벗을 결정한 순간을 짚어 드릴게요.', en: 'I’ll pinpoint when founders decided to pivot.' },
    desc: { ko: '[샘플] 지표가 방향을 바꾸라고 말한 때를 정리해요.', en: '[Sample] When the numbers said change course.' },
    mode: 'ask',
    prompt: { ko: '피벗을 결정한 순간은 언제였나요?', en: 'When is the right time to pivot?' },
    stat: { videos: 5, moments: 14 },
  },
  {
    id: 'seed-rejections', categories: ['pick', 'invest'], emoji: '📮',
    title: { ko: '투자 거절에서 배운 점을 모아 드릴게요.', en: 'I’ll gather what founders learned from investor “no”s.' },
    desc: { ko: '[샘플] 시드 라운드에서 거절당한 경험과 다음 행동.', en: '[Sample] Seed-round rejections and what came next.' },
    mode: 'ask',
    prompt: { ko: '첫 투자를 받을 때 가장 어려웠던 점은 무엇인가요?', en: 'What went wrong in their first fundraise?' },
    stat: { videos: 6, moments: 18 },
  },
  {
    id: 'cofounder-split', categories: ['team'], emoji: '🧩',
    title: { ko: '공동창업자와 역할을 나눈 방법을 알려 드릴게요.', en: 'I’ll show how co-founders split roles.' },
    desc: { ko: '[샘플] 지분과 역할을 정한 기준, 갈등을 푼 장면.', en: '[Sample] Equity, roles, and resolving conflict.' },
    mode: 'ask',
    prompt: { ko: '공동창업자와의 갈등은 어떻게 풀었나요?', en: 'How did co-founders resolve conflicts?' },
    stat: { videos: 4, moments: 11 },
  },
  {
    id: 'search-hiring', categories: ['team'], emoji: '🔎',
    title: { ko: '첫 채용 이야기가 나온 장면을 찾아 드릴게요.', en: 'I’ll find moments about first hires.' },
    desc: { ko: '[샘플] 답변 없이 장면 목록만 페이지로 넘겨 봐요.', en: '[Sample] Moments only, paged, no AI answer.' },
    mode: 'search',
    prompt: { ko: '첫 채용', en: 'first hire' },
    stat: { videos: 9, moments: 31 },
  },
  {
    id: 'videos-ko-2026', categories: ['early', 'invest'], emoji: '🗂️',
    title: { ko: '올해 올라온 EO Korea 영상을 보여 드릴게요.', en: 'I’ll list this year’s EO Korea videos.' },
    desc: { ko: '[샘플] 2026년 영상을 최신순으로 훑어봐요.', en: '[Sample] 2026 uploads, newest first.' },
    mode: 'videos',
    prompt: { ko: '', en: '' },
    filters: { channel: 'ko', from: '2026', to: '2026' },
    stat: { videos: 14, moments: 0 },
  },
  {
    id: 'videos-en', categories: ['invest', 'team'], emoji: '🌐',
    title: { ko: '영어 채널 EO의 영상을 모아 드릴게요.', en: 'I’ll list videos from the English EO channel.' },
    desc: { ko: '[샘플] 영어 인터뷰만 골라 봐요.', en: '[Sample] English-language interviews only.' },
    mode: 'videos',
    prompt: { ko: '', en: '' },
    filters: { channel: 'en' },
    stat: { videos: 12, moments: 0 },
  },
  {
    id: 'hiring-engineers', categories: ['team', 'pick'], emoji: '🛠️',
    title: { ko: '첫 엔지니어 채용 기준을 정리해 드릴게요.', en: 'I’ll sum up how they hired the first engineers.' },
    desc: { ko: '[샘플] 기술 창업자가 처음 사람을 뽑은 기준.', en: '[Sample] What technical founders looked for first.' },
    mode: 'ask',
    prompt: { ko: '첫 엔지니어는 어떻게 채용했나요?', en: 'How do you hire the first engineers?' },
    filters: { channel: 'all' },
    stat: { videos: 3, moments: 9 },
  },
  {
    id: 'series-a-runway', categories: ['invest'], emoji: '⏳',
    title: { ko: '시리즈 A 직전의 버티기를 찾아 드릴게요.', en: 'I’ll find how they survived before Series A.' },
    desc: { ko: '[샘플] 런웨이가 짧아졌을 때 내린 결정들.', en: '[Sample] Decisions made when runway got short.' },
    mode: 'search',
    prompt: { ko: '시리즈 A 런웨이 위기', en: 'runway before series A' },
    stat: { videos: 4, moments: 10 },
  },
];

export const EXAMPLES = [
  { ko: '첫 고객 100명은 어떻게 모았나요?', en: 'How did founders find their first customers?' },
  { ko: '공동창업자와의 갈등은 어떻게 풀었나요?', en: 'When is the right time to pivot?' },
  { ko: '피벗을 결정한 순간은 언제였나요?', en: 'How do you hire the first engineers?' },
  { ko: '첫 투자를 받을 때 가장 어려웠던 점', en: 'What went wrong in their first fundraise?' },
  { ko: '가격을 올린 이유는 무엇이었나요?', en: 'Why did they raise prices?' },
];
