// UI strings. Korean first; English mirrors every key.
// Values are plain text and are only ever assigned with textContent / setAttribute.

const STRINGS = {
  ko: {
    title: 'eo-search · EO 인터뷰 색인',
    brandSub: 'EO 인터뷰 색인',
    mockBanner: '샘플 모드 · 지어낸 예시 데이터로 동작합니다',
    headline: '창업가가 직접 한 말에서 답을 찾습니다',
    lede: 'EO 인터뷰 영상의 자막을 뒤져 질문에 답하고, 그 말이 나온 장면을 바로 틀어 드립니다.',
    queryLabel: '질문',
    placeholder: '예: 첫 고객 100명은 어떻게 모았나요?',
    submit: '찾기',
    stop: '중지',
    modeLegend: '결과 형식',
    modeAsk: '답변 받기',
    modeSearch: '검색만',
    channelLegend: '채널',
    chAll: '전체 채널',
    chKo: 'EO Korea',
    chEn: 'EO (영어)',
    examplesLabel: '이렇게 물어보세요',
    examples: [
      '첫 고객 100명은 어떻게 모았나요?',
      '공동창업자와의 갈등은 어떻게 풀었나요?',
      '피벗을 결정한 순간은 언제였나요?',
      '첫 투자를 받을 때 가장 어려웠던 점',
    ],
    answer: '답변',
    sourcesBare: '출처',
    sources: (n) => `출처 ${n}개`,
    results: (n) => `검색 결과 ${n}건`,
    findingSources: '관련 구간을 찾는 중…',
    writing: '답변을 쓰는 중…',
    answerNote: '자막을 바탕으로 AI가 쓴 답변입니다. 번호를 누르면 근거가 된 장면으로 갑니다.',
    stopped: '답변을 중지했습니다.',
    srDone: (n) => `답변 완료. 출처 ${n}개.`,
    srResults: (n) => `검색 결과 ${n}건.`,
    play: '이 구간 재생',
    playAria: (title, range) => `${title}, ${range} 구간 재생`,
    openYT: 'YouTube에서 보기',
    openYTAria: (title) => `${title}, YouTube에서 열기 (새 창)`,
    closePlayer: '영상 닫기',
    nowPlaying: '재생 중',
    mockPlayer: '샘플 영상 자리입니다',
    mockPlayerSub: (t) => `실제 서비스에서는 여기서 ${t}부터 재생됩니다.`,
    channelKo: 'EO Korea',
    channelEn: 'EO (영어)',
    citeTitle: (n, title, range) => `출처 ${n}: ${title} (${range})`,
    emptyTitle: '맞는 구간을 찾지 못했어요',
    emptyBody: '표현을 바꾸거나, 채널을 ‘전체 채널’로 두고 다시 찾아보세요.',
    errorTitle: '결과를 가져오지 못했어요',
    errorBody: '검색 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
    errorStream: '답변을 쓰는 도중 문제가 생겼습니다.',
    rateTitle: '요청이 너무 많아요',
    rateBody: '짧은 시간에 요청이 몰렸습니다. 잠시 쉬었다가 다시 시도해 주세요.',
    rateBodySec: (s) => `짧은 시간에 요청이 몰렸습니다. ${s}초 뒤에 다시 시도해 주세요.`,
    badRequest: '질문을 처리할 수 없습니다. 1~500자로 다시 적어 주세요.',
    retry: '다시 시도',
    idleTitle: '질문 하나로 수백 편의 인터뷰를 넘겨 봅니다',
    idleBody: '답변의 [1], [2] 번호는 영상 속 구간을 가리킵니다. 카드를 누르면 그 장면부터 재생됩니다.',
    asrNote: '자막은 자동 음성 인식(ASR)으로 만들어 오류가 있을 수 있습니다.',
    rights: '영상의 권리는 EO에 있으며, 이 도구는 비공식 검색 도구입니다.',
    linkKo: 'EO Korea 채널',
    linkEn: 'EO 채널',
    stats: (v, c) => `영상 ${v}편 · 구간 ${c}개 색인`,
  },
  en: {
    title: 'eo-search · EO interview index',
    brandSub: 'EO interview index',
    mockBanner: 'Sample mode · running on invented demo data',
    headline: 'Answers, in the founders’ own words',
    lede: 'Searches the transcripts of EO interviews, answers your question, and plays the exact moment it was said.',
    queryLabel: 'Question',
    placeholder: 'e.g. How did they land their first 100 customers?',
    submit: 'Search',
    stop: 'Stop',
    modeLegend: 'Result type',
    modeAsk: 'Answer',
    modeSearch: 'Search only',
    channelLegend: 'Channel',
    chAll: 'All channels',
    chKo: 'EO Korea',
    chEn: 'EO (English)',
    examplesLabel: 'Try asking',
    examples: [
      'How did founders find their first customers?',
      'When is the right time to pivot?',
      'How do you hire the first engineers?',
      'What went wrong in their first fundraise?',
    ],
    answer: 'Answer',
    sourcesBare: 'Sources',
    sources: (n) => `${n} source${n === 1 ? '' : 's'}`,
    results: (n) => `${n} result${n === 1 ? '' : 's'}`,
    findingSources: 'Finding relevant moments…',
    writing: 'Writing the answer…',
    answerNote: 'Written by AI from transcripts. Tap a number to jump to the moment it came from.',
    stopped: 'Answer stopped.',
    srDone: (n) => `Answer complete. ${n} sources.`,
    srResults: (n) => `${n} results.`,
    play: 'Play this segment',
    playAria: (title, range) => `${title}, play ${range}`,
    openYT: 'Open on YouTube',
    openYTAria: (title) => `${title}, open on YouTube (new tab)`,
    closePlayer: 'Close video',
    nowPlaying: 'Playing',
    mockPlayer: 'Sample video placeholder',
    mockPlayerSub: (t) => `In the live service the video plays here from ${t}.`,
    channelKo: 'EO Korea',
    channelEn: 'EO (English)',
    citeTitle: (n, title, range) => `Source ${n}: ${title} (${range})`,
    emptyTitle: 'No matching moments',
    emptyBody: 'Try different wording, or set the channel to “All channels”.',
    errorTitle: 'Couldn’t load results',
    errorBody: 'The search server could not be reached. Please try again shortly.',
    errorStream: 'Something went wrong while writing the answer.',
    rateTitle: 'Too many requests',
    rateBody: 'Lots of questions in a short time. Take a breath and try again in a moment.',
    rateBodySec: (s) => `Lots of questions in a short time. Try again in ${s} seconds.`,
    badRequest: 'That question couldn’t be processed. Keep it between 1 and 500 characters.',
    retry: 'Try again',
    idleTitle: 'One question, hundreds of interviews',
    idleBody: 'Numbers like [1] and [2] in an answer point to moments in the videos. Tap a card to play from that moment.',
    asrNote: 'Transcripts are ASR-generated and may contain errors.',
    rights: 'Videos belong to EO. This is an unofficial search tool.',
    linkKo: 'EO Korea channel',
    linkEn: 'EO channel',
    stats: (v, c) => `${v} videos · ${c} segments indexed`,
  },
};

const STORE_KEY = 'eo-search.lang';
let current = 'ko';

export function detectLang() {
  const fromUrl = new URLSearchParams(location.search).get('lang');
  if (fromUrl === 'ko' || fromUrl === 'en') return fromUrl;
  try {
    const saved = localStorage.getItem(STORE_KEY);
    if (saved === 'ko' || saved === 'en') return saved;
  } catch { /* storage may be blocked */ }
  const prefs = navigator.languages && navigator.languages.length ? navigator.languages : [navigator.language || 'ko'];
  for (const l of prefs) {
    const base = String(l).toLowerCase().slice(0, 2);
    if (base === 'ko') return 'ko';
    if (base === 'en') return 'en';
  }
  return 'ko';
}

export function setLang(lang, persist = false) {
  current = lang === 'en' ? 'en' : 'ko';
  if (persist) {
    try { localStorage.setItem(STORE_KEY, current); } catch { /* ignore */ }
  }
  return current;
}

export function lang() {
  return current;
}

export function t(key, ...args) {
  const v = STRINGS[current][key] ?? STRINGS.ko[key];
  return typeof v === 'function' ? v(...args) : v;
}

export function applyStatic(root = document) {
  document.documentElement.lang = current;
  document.title = t('title');
  for (const el of root.querySelectorAll('[data-i18n]')) el.textContent = t(el.dataset.i18n);
  for (const el of root.querySelectorAll('[data-i18n-placeholder]')) el.setAttribute('placeholder', t(el.dataset.i18nPlaceholder));
}

export function formatNumber(n) {
  return new Intl.NumberFormat(current === 'ko' ? 'ko-KR' : 'en-US').format(n);
}

export function formatDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!m) return '';
  if (current === 'ko') return `${m[1]}.${m[2]}.${m[3]}`;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return new Intl.DateTimeFormat('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(d);
}
