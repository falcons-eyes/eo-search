// UI strings. Korean first; English mirrors every key.
// Values are plain text and are only ever assigned with textContent / setAttribute.

/** “…”로 / “…”으로 찾음, chosen from the last Hangul syllable's final consonant. */
function roParticle(q) {
  const last = String(q).trim().replace(/[\s"'”’)\].,!?…]+$/, '').slice(-1);
  const code = last.charCodeAt(0) - 0xac00;
  if (code < 0 || code > 11171) return '';
  const jong = code % 28;
  return jong === 0 || jong === 8 ? '로 찾음' : '으로 찾음';
}

const STRINGS = {
  ko: {
    title: 'eo-search · EO 창업가 인터뷰 검색',
    skip: '본문으로 건너뛰기',
    brandSub: 'EO 인터뷰 검색',
    mockBanner: '샘플 모드 · 지어낸 예시 데이터로 동작합니다',
    mockBannerV1: '샘플 모드(v1 서버 흉내) · 새 기능은 꺼져 있습니다',
    headline: '창업가가 직접 한 말에서 답을 찾습니다',
    lede: 'EO 인터뷰 자막에서 근거가 되는 장면을 찾아 답하고, 그 장면을 바로 틀어 드립니다.',
    queryLabel: '질문 또는 검색어',
    placeholder: '예: 첫 고객 100명은 어떻게 모았나요?',
    placeholderSearch: '찾을 내용 (예: 피벗, 첫 채용)',
    submit: '찾기',
    submitAsk: '답변 받기',
    stop: '중지',
    modeLegend: '결과 형식',
    modeAsk: '답변',
    modeSearch: '검색만',
    channelLegend: '채널',
    chAll: '전체',
    chKo: 'EO Korea',
    chEn: 'EO',
    periodLegend: '기간',
    periodFrom: '시작 연도',
    periodTo: '끝 연도',
    periodAny: '전체',
    periodAnyFrom: '처음부터',
    periodAnyTo: '지금까지',
    sortLabel: '정렬',
    sortRelevance: '관련도순',
    sortNewest: '최신순',
    sortOldest: '오래된순',
    shortcuts: '단축키',
    shortcutsTitle: '키보드 단축키',
    close: '닫기',
    keyFocus: '검색창으로 이동',
    keyNext: '다음 근거 장면 재생',
    keyPrev: '이전 근거 장면 재생',
    keyEsc: '자동완성·재생기·창 닫기',
    keyHelp: '이 도움말 열기',
    keyEnter: '질문 보내기',
    keyArrows: '자동완성 후보 이동',
    keysSingle: '한 글자 단축키(/ ? J K) 사용',
    keysSingleHint: '끄면 음성 입력이나 화면 낭독기 단축키와 겹치지 않아요. Enter·Esc·방향키는 그대로 작동해요.',
    skipPlayer: '재생기로 건너뛰기',
    keysOn: '한 글자 단축키를 켰어요.',
    keysOff: '한 글자 단축키를 껐어요.',
    citeWord: '근거',
    videoLoadFailed: '영상 정보를 불러오지 못했어요.',
    examplesLabel: '이렇게 물어보세요',
    examples: [
      '첫 고객 100명은 어떻게 모았나요?',
      '공동창업자와의 갈등은 어떻게 풀었나요?',
      '피벗을 결정한 순간은 언제였나요?',
      '첫 투자를 받을 때 가장 어려웠던 점',
    ],
    networkTitle: '색인된 채널',
    networkVideos: (n) => `영상 ${n}편`,
    networkRange: (a, b) => `${a} – ${b}`,
    networkIndexed: (d) => `${d} 갱신`,
    networkTotal: (v, c) => `영상 ${v}편 · 장면 ${c}개`,
    latestTitle: '최근 올라온 영상',
    latestAll: '전체 채널',
    moreVideos: '영상 더 보기',
    videosTotal: (n) => `${n}편`,
    answerLabel: '답변',
    sourcesTitle: (n) => `근거 장면 ${n}개`,
    sourcesBare: '근거 장면',
    searchedAs: (q) => `검색어 “${q}”${roParticle(q)}`,
    findingSources: '관련 장면을 찾는 중…',
    writing: '답변을 쓰는 중…',
    answerNote: 'AI가 자막을 바탕으로 쓴 답변입니다. 번호를 누르면 그 장면이 재생됩니다.',
    stopped: '답변을 중지했습니다.',
    srDone: (n) => `답변 완료. 근거 장면 ${n}개.`,
    srResults: (n) => `검색 결과 ${n}건.`,
    srGroups: (v, m) => `영상 ${v}편에서 장면 ${m}개를 찾았습니다.`,
    srMoreLoaded: (n) => `${n}건을 더 불러왔습니다.`,
    followupsTitle: '이어서 물어보기',
    followupLabel: '이어서 질문하기',
    followupPlaceholder: '이 답변에 이어서 물어보세요',
    followupSubmit: '이어서 묻기',
    newThread: '새 질문',
    copyLink: '링크 복사',
    copyText: '답변 복사',
    copiedLink: '링크를 복사했어요',
    copiedText: '답변을 복사했어요',
    copyFailed: '복사하지 못했어요. 직접 선택해 복사해 주세요.',
    sharedAnswer: '공유된 답변',
    sharedAt: (d) => `${d}에 만든 답변`,
    sharedMissing: '공유된 답변을 찾을 수 없어요',
    sharedMissingBody: '링크가 만료되었거나 잘못되었습니다. 같은 질문으로 다시 물어볼 수 있어요.',
    askAgain: '이 질문 다시 하기',
    play: '재생',
    playAt: (t) => `${t}부터 재생`,
    playAria: (title, range) => `${title}, ${range} 장면 재생`,
    playing: '재생 중',
    openYT: 'YouTube',
    openYTAria: (title) => `${title}, YouTube에서 열기 (새 창)`,
    closePlayer: '재생기 닫기',
    nowPlaying: '지금 재생 중',
    prevMoment: '이전 장면',
    nextMoment: '다음 장면',
    momentOf: (i, n) => `${i} / ${n}`,
    railIdleTitle: '근거 장면을 여기서 봅니다',
    railIdleBody: '답변의 번호나 장면 목록을 누르면 이 자리에서 그 순간부터 재생됩니다.',
    railStart: '1번 장면부터 보기',
    mockPlayer: '샘플 영상 자리입니다',
    mockPlayerSub: (t) => `실제 서비스에서는 여기서 ${t}부터 재생됩니다.`,
    channelKo: 'EO Korea',
    channelEn: 'EO',
    citeTitle: (n, title, range) => `근거 ${n}: ${title} (${range})`,
    moreInVideo: '이 영상에서 더 찾기',
    moreInVideoLoading: '이 영상에서 찾는 중…',
    moreInVideoNone: '이 영상에서 더 찾은 장면이 없어요.',
    videoPage: '영상 페이지',
    loadMore: '결과 더 보기',
    loading: '불러오는 중…',
    resultsTitle: (n) => `검색 결과 ${n}건`,
    groupsTitle: (v) => `영상 ${v}편`,
    momentsCount: (n) => `장면 ${n}개`,
    videoFindLabel: '이 영상에서 찾기',
    videoFindPlaceholder: '이 영상에서 찾을 내용',
    videoFindSubmit: '찾기',
    videoMomentsTitle: (n) => `이 영상에서 찾은 장면 ${n}개`,
    videoBack: '뒤로',
    videoMissing: '영상을 찾을 수 없어요',
    videoChunks: (n) => `자막 장면 ${n}개 색인`,
    durationLabel: '길이',
    suggestLabel: '자동완성',
    suggestName: '이름',
    suggestVideos: (n) => `영상 ${n}개`,
    suggestVideo: '영상',
    suggestPerson: '인물',
    suggestCompany: '회사',
    suggestOther: '검색어',
    suggestCount: (n) => `자동완성 후보 ${n}개. 위아래 화살표로 고르세요.`,
    filtersNextTurn: '바뀐 조건은 다음 질문부터 적용됩니다.',
    filterSummaryAll: '전체 채널',
    filterSummaryRange: (a, b) => `${a || '처음'} – ${b || '지금'}`,
    emptyTitle: '맞는 장면을 찾지 못했어요',
    emptyBody: '표현을 바꾸거나, 채널과 기간을 ‘전체’로 두고 다시 찾아보세요.',
    errorTitle: '결과를 가져오지 못했어요',
    errorBody: '검색 서버에 연결하지 못했습니다. 잠시 뒤 다시 시도해 주세요.',
    errorStream: '답변을 쓰다가 연결이 끊겼어요. 다시 시도하면 처음부터 다시 씁니다.',
    errorLlm: '지금은 AI가 답변을 쓸 수 없어요. 아래 근거 장면은 그대로 재생할 수 있고, 잠시 뒤 다시 시도해 보세요.',
    rateTitle: '요청이 너무 많아요',
    rateBody: '짧은 시간에 요청이 몰렸습니다. 잠시 쉬었다가 다시 시도해 주세요.',
    rateBodySec: (s) => `짧은 시간에 요청이 몰렸습니다. ${s}초 뒤에 다시 시도해 주세요.`,
    badRequest: '질문을 처리할 수 없습니다. 1~500자로 다시 적어 주세요.',
    retry: '다시 시도',
    asrNote: '자막은 자동 음성 인식(ASR)으로 만들어 오류가 있을 수 있습니다.',
    rights: '영상의 권리는 EO에 있으며, eo-search는 비공식 검색 도구입니다.',
    linkKo: 'EO Korea 채널',
    linkEn: 'EO 채널',
    stats: (v, c) => `영상 ${v}편 · 장면 ${c}개 색인`,
    you: '질문',
  },
  en: {
    title: 'eo-search · Search EO founder interviews',
    skip: 'Skip to content',
    brandSub: 'EO interview search',
    mockBanner: 'Sample mode · running on invented demo data',
    mockBannerV1: 'Sample mode (v1 server) · new features are off',
    headline: 'Answers, in the founders’ own words',
    lede: 'Finds the moments in EO interviews that answer your question, and plays them on the spot.',
    queryLabel: 'Question or search terms',
    placeholder: 'e.g. How did they land their first 100 customers?',
    placeholderSearch: 'What to find (e.g. pivot, first hire)',
    submit: 'Search',
    submitAsk: 'Get answer',
    stop: 'Stop',
    modeLegend: 'Result type',
    modeAsk: 'Answer',
    modeSearch: 'Search only',
    channelLegend: 'Channel',
    chAll: 'All',
    chKo: 'EO Korea',
    chEn: 'EO',
    periodLegend: 'Period',
    periodFrom: 'From year',
    periodTo: 'To year',
    periodAny: 'Any',
    periodAnyFrom: 'Earliest',
    periodAnyTo: 'Latest',
    sortLabel: 'Sort',
    sortRelevance: 'Relevance',
    sortNewest: 'Newest',
    sortOldest: 'Oldest',
    shortcuts: 'Shortcuts',
    shortcutsTitle: 'Keyboard shortcuts',
    close: 'Close',
    keyFocus: 'Focus the search field',
    keyNext: 'Play next cited moment',
    keyPrev: 'Play previous cited moment',
    keyEsc: 'Close suggestions, player or dialog',
    keyHelp: 'Open this help',
    keyEnter: 'Send the question',
    keyArrows: 'Move through suggestions',
    keysSingle: 'Use single-key shortcuts (/ ? J K)',
    keysSingleHint: 'Turn off to avoid clashes with voice control or screen-reader keys. Enter, Esc and arrow keys keep working.',
    skipPlayer: 'Skip to player',
    keysOn: 'Single-key shortcuts on.',
    keysOff: 'Single-key shortcuts off.',
    citeWord: 'Source',
    videoLoadFailed: 'Could not load this video.',
    examplesLabel: 'Try asking',
    examples: [
      'How did founders find their first customers?',
      'When is the right time to pivot?',
      'How do you hire the first engineers?',
      'What went wrong in their first fundraise?',
    ],
    networkTitle: 'Indexed channels',
    networkVideos: (n) => `${n} videos`,
    networkRange: (a, b) => `${a} – ${b}`,
    networkIndexed: (d) => `Updated ${d}`,
    networkTotal: (v, c) => `${v} videos · ${c} moments`,
    latestTitle: 'Latest videos',
    latestAll: 'All channels',
    moreVideos: 'More videos',
    videosTotal: (n) => `${n} videos`,
    answerLabel: 'Answer',
    sourcesTitle: (n) => `${n} cited moment${n === 1 ? '' : 's'}`,
    sourcesBare: 'Cited moments',
    searchedAs: (q) => `Searched as “${q}”`,
    findingSources: 'Finding relevant moments…',
    writing: 'Writing the answer…',
    answerNote: 'Written by AI from transcripts. Select a number to play that moment.',
    stopped: 'Answer stopped.',
    srDone: (n) => `Answer complete. ${n} cited moments.`,
    srResults: (n) => `${n} results.`,
    srGroups: (v, m) => `${m} moments in ${v} videos.`,
    srMoreLoaded: (n) => `Loaded ${n} more.`,
    followupsTitle: 'Ask a follow-up',
    followupLabel: 'Follow-up question',
    followupPlaceholder: 'Ask a follow-up to this answer',
    followupSubmit: 'Ask follow-up',
    newThread: 'New question',
    copyLink: 'Copy link',
    copyText: 'Copy answer',
    copiedLink: 'Link copied',
    copiedText: 'Answer copied',
    copyFailed: 'Couldn’t copy. Please select and copy it manually.',
    sharedAnswer: 'Shared answer',
    sharedAt: (d) => `Answered ${d}`,
    sharedMissing: 'This shared answer is gone',
    sharedMissingBody: 'The link has expired or is invalid. You can ask the same question again.',
    askAgain: 'Ask this again',
    play: 'Play',
    playAt: (t) => `Play from ${t}`,
    playAria: (title, range) => `${title}, play ${range}`,
    playing: 'Playing',
    openYT: 'YouTube',
    openYTAria: (title) => `${title}, open on YouTube (new tab)`,
    closePlayer: 'Close player',
    nowPlaying: 'Now playing',
    prevMoment: 'Previous',
    nextMoment: 'Next',
    momentOf: (i, n) => `${i} / ${n}`,
    railIdleTitle: 'Cited moments play here',
    railIdleBody: 'Select a number in the answer, or a moment in the list, to play it here from that second.',
    railStart: 'Start with moment 1',
    mockPlayer: 'Sample video placeholder',
    mockPlayerSub: (t) => `In the live service the video plays here from ${t}.`,
    channelKo: 'EO Korea',
    channelEn: 'EO',
    citeTitle: (n, title, range) => `Source ${n}: ${title} (${range})`,
    moreInVideo: 'Find more in this video',
    moreInVideoLoading: 'Searching this video…',
    moreInVideoNone: 'No more moments found in this video.',
    videoPage: 'Video page',
    loadMore: 'More results',
    loading: 'Loading…',
    resultsTitle: (n) => `${n} result${n === 1 ? '' : 's'}`,
    groupsTitle: (v) => `${v} video${v === 1 ? '' : 's'}`,
    momentsCount: (n) => `${n} moment${n === 1 ? '' : 's'}`,
    videoFindLabel: 'Search inside this video',
    videoFindPlaceholder: 'What to find in this video',
    videoFindSubmit: 'Find',
    videoMomentsTitle: (n) => `${n} moment${n === 1 ? '' : 's'} in this video`,
    videoBack: 'Back',
    videoMissing: 'Video not found',
    videoChunks: (n) => `${n} transcript moments indexed`,
    durationLabel: 'Length',
    suggestLabel: 'Suggestions',
    suggestName: 'Name',
    suggestVideos: (n) => `${n} video${n === 1 ? '' : 's'}`,
    suggestVideo: 'Video',
    suggestPerson: 'Person',
    suggestCompany: 'Company',
    suggestOther: 'Search',
    suggestCount: (n) => `${n} suggestion${n === 1 ? '' : 's'}. Use up and down arrows to choose.`,
    filtersNextTurn: 'Changed filters apply from your next question.',
    filterSummaryAll: 'All channels',
    filterSummaryRange: (a, b) => `${a || 'Earliest'} – ${b || 'Latest'}`,
    emptyTitle: 'No matching moments',
    emptyBody: 'Try different wording, or set channel and period back to “All”.',
    errorTitle: 'Couldn’t load results',
    errorBody: 'The search server could not be reached. Please try again shortly.',
    errorStream: 'The connection dropped while writing the answer. Try again to rewrite it.',
    errorLlm: 'The AI can’t write answers right now. The cited moments below still play; try again shortly.',
    rateTitle: 'Too many requests',
    rateBody: 'Lots of requests in a short time. Take a breath and try again in a moment.',
    rateBodySec: (s) => `Lots of requests in a short time. Try again in ${s} seconds.`,
    badRequest: 'That question couldn’t be processed. Keep it between 1 and 500 characters.',
    retry: 'Try again',
    asrNote: 'Transcripts are ASR-generated and may contain errors.',
    rights: 'Videos belong to EO. eo-search is an unofficial search tool.',
    linkKo: 'EO Korea channel',
    linkEn: 'EO channel',
    stats: (v, c) => `${v} videos · ${c} moments indexed`,
    you: 'Question',
  },
};

const STORE_KEY = 'eo-search.lang';
let current = 'ko';

/** URL ?lang= wins, then the saved choice, then Korean. Browser locale is deliberately ignored. */
export function detectLang() {
  const fromUrl = new URLSearchParams(location.search).get('lang');
  if (fromUrl === 'ko' || fromUrl === 'en') return fromUrl;
  try {
    const saved = localStorage.getItem(STORE_KEY);
    if (saved === 'ko' || saved === 'en') return saved;
  } catch { /* storage may be blocked */ }
  return 'ko';
}

export function setLang(next, persist = false) {
  current = next === 'en' ? 'en' : 'ko';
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
  for (const node of root.querySelectorAll('[data-i18n]')) node.textContent = t(node.dataset.i18n);
  for (const node of root.querySelectorAll('[data-i18n-placeholder]')) node.setAttribute('placeholder', t(node.dataset.i18nPlaceholder));
  for (const node of root.querySelectorAll('[data-i18n-label]')) node.setAttribute('aria-label', t(node.dataset.i18nLabel));
}

export function formatNumber(n) {
  return new Intl.NumberFormat(current === 'ko' ? 'ko-KR' : 'en-US').format(n);
}

export function formatDate(iso) {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
  if (!m) return '';
  if (current === 'ko') return `${m[1]}.${m[2]}.${m[3]}`;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return new Intl.DateTimeFormat('en-US', { year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC' }).format(d);
}

export function formatMonth(iso) {
  const m = /^(\d{4})-(\d{2})/.exec(String(iso || ''));
  if (!m) return '';
  if (current === 'ko') return `${m[1]}.${m[2]}`;
  const d = new Date(Date.UTC(+m[1], +m[2] - 1, 1));
  return new Intl.DateTimeFormat('en-US', { year: 'numeric', month: 'short', timeZone: 'UTC' }).format(d);
}
