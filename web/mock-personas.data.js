// Sample-mode stub for "CEO와 대화" (?mock=1). EVERYTHING HERE IS INVENTED.
// The six people, their companies, beliefs, stories and quotes are fictional
// and were written for the demo; none of it comes from EO videos or from any
// real person. Video ids point at mock.js's placeholder videos ("SAMPLEvid…").
//
// Shape: the public profile of docs/API.md v4 (GET /api/personas/{id}) minus
// what mock.js derives (n_videos, era, thumb_video_id, channel, videos), plus
// `answer` (the canned first answer, first person, [n] = the person's moments
// in order) used only by the mock's /ask.

export const PERSONAS = [
  {
    id: 'kim-sample',
    name: { ko: '김샘플', en: 'Sample Kim' },
    aliases: ['샘플킴'],
    company: { ko: '샘플랩스', en: 'Sample Labs' },
    role: { ko: '창업자·대표', en: 'Founder & CEO' },
    kind: 'founder',
    lang: 'ko',
    featured: true,
    videos: ['SAMPLEvid01', 'SAMPLEvid21', 'SAMPLEvid28'],
    tagline: { ko: '첫 고객은 광고가 아니라 발로 찾는다', en: 'First customers come from legwork, not ads' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 샘플랩스를 세워 B2B 도구를 만들었고, 인터뷰에서 첫 고객 100명을 직접 찾아다닌 이야기와 가격을 세 배로 올린 결정을 이야기했다고 가정했어요.',
      en: 'A made-up sample person. Founded Sample Labs to build B2B tools, and (in this demo) talks about finding the first 100 customers in person and tripling the price.',
    },
    beliefs: [
      { text: { ko: '첫 고객은 광고가 아니라 한 명씩 직접 만나서 얻는다.', en: 'You win the first customers one meeting at a time, not with ads.' }, video_id: 'SAMPLEvid01', start: 148 },
      { text: { ko: '거절 사유를 적어 두면 다음 제안서가 바뀐다.', en: 'Writing down every “no” changes the next pitch.' }, video_id: 'SAMPLEvid01', start: 612 },
      { text: { ko: '가격은 비용이 아니라 고객이 얻는 가치에서 출발한다.', en: 'Price starts from the value the customer gets, not your cost.' }, video_id: 'SAMPLEvid21', start: 233 },
      { text: { ko: '처음 회사를 세울 때는 할 일보다 하지 않을 일을 먼저 정한다.', en: 'When you start, decide what you will not do before what you will.' }, video_id: 'SAMPLEvid28', start: 301 },
    ],
    stories: [
      { title: { ko: '석 달 동안 100곳을 찾아간 일', en: 'A hundred visits in three months' }, summary: { ko: '제품이 완성되기 전, 잠재 고객 사무실을 직접 찾아가 문제를 듣고 첫 계약을 따냈다는 가상의 이야기예요.', en: 'An invented story of visiting prospects before the product was done, hearing their problems and landing the first contract.' }, video_id: 'SAMPLEvid01', start: 402 },
      { title: { ko: '가격을 세 배로 올린 날', en: 'The day the price tripled' }, summary: { ko: '고객 인터뷰 끝에 가격을 크게 올렸는데 이탈이 거의 없었다는 가상의 결정 과정이에요.', en: 'A fictional decision to raise the price sharply after customer interviews, with almost no churn.' }, video_id: 'SAMPLEvid21', start: 655 },
    ],
    quotes: [
      { text: '(샘플 문장) 제품보다 먼저 고객 앞에 앉아 있는 게 제 일이었어요.', video_id: 'SAMPLEvid01', start: 160 },
      { text: '(샘플 문장) 거절당한 이유를 다 적어 두니까 다음 미팅이 달라지더라고요.', video_id: 'SAMPLEvid01', start: 630 },
      { text: '(샘플 문장) 가격은 용기의 문제였어요.', video_id: 'SAMPLEvid21', start: 700 },
    ],
    style: { summary: { ko: '차분한 존댓말로, 겪은 일을 시간 순서대로 풀어 설명해요.', en: 'Calm and polite; tells what happened in order.' } },
    topics: [{ ko: '첫 고객', en: 'First customers' }, { ko: '가격 정하기', en: 'Pricing' }, { ko: '초기 창업', en: 'Starting up' }, { ko: 'B2B 영업', en: 'B2B sales' }],
    starters: {
      ko: ['첫 고객 100명은 어떻게 찾으셨어요?', '가격을 올릴 때 무엇이 가장 두려웠나요?', '거절은 어떻게 기록하셨어요?'],
      en: ['How did you find your first 100 customers?', 'What scared you most about raising the price?', 'How did you keep track of rejections?'],
    },
    answer: {
      ko: '저는 광고보다 사람을 먼저 만났어요. 제품이 다 만들어지기 전부터 잠재 고객 사무실을 한 곳씩 찾아갔죠 [1].\n\n- **직접 찾아가기**: 문제를 듣는 게 먼저였고, 그 대화가 첫 계약으로 이어졌어요 [2]\n- **거절 기록하기**: “아니요”라는 답을 들을 때마다 이유를 적어 두고 다음 제안서를 고쳤어요 [3]\n- **가격은 나중에, 그러나 용기 있게**: 고객이 얻는 가치를 알고 나서 가격을 다시 정했어요 [4]\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요.)',
      en: 'I met people before I bought any ads. Before the product was finished I was visiting prospects one office at a time [1].\n\n- **Going in person**: listening to the problem came first, and those talks turned into the first contract [2]\n- **Logging every no**: I wrote down why, and rewrote the next pitch [3]\n- **Pricing later, but bravely**: once I knew the value, I reset the price [4]\n\n(Sample mode: an invented answer from an invented person.)',
    },
  },
  {
    id: 'lee-demo',
    name: { ko: '이데모', en: 'Demo Lee' },
    aliases: [],
    company: { ko: '데모커머스', en: 'Demo Commerce' },
    role: { ko: '대표이사', en: 'CEO' },
    kind: 'ceo',
    lang: 'ko',
    featured: true,
    videos: ['SAMPLEvid04', 'SAMPLEvid17'],
    tagline: { ko: '지표가 말하면 피벗을 미루지 않는다', en: 'When the numbers speak, pivot now' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 데모커머스를 이끌며 세 번 방향을 바꿨고, 광고비 없이 첫 히트 상품을 만든 과정을 이야기했다고 가정했어요.',
      en: 'A made-up sample person. Runs Demo Commerce, changed direction three times, and (in this demo) explains a first hit product made without ad spend.',
    },
    beliefs: [
      { text: { ko: '피벗은 감이 아니라 재구매 지표로 결정한다.', en: 'Pivot on repeat-purchase data, not on a hunch.' }, video_id: 'SAMPLEvid04', start: 320 },
      { text: { ko: '팀에게는 바꾸는 이유를 숫자로 먼저 보여 준다.', en: 'Show the team the numbers before asking them to change course.' }, video_id: 'SAMPLEvid04', start: 1210 },
      { text: { ko: '광고비가 없으면 고객이 자랑하고 싶은 물건을 만든다.', en: 'With no ad budget, make something customers want to show off.' }, video_id: 'SAMPLEvid17', start: 245 },
    ],
    stories: [
      { title: { ko: '세 번째 피벗', en: 'The third pivot' }, summary: { ko: '매출은 늘었지만 재구매가 없어 주력 상품을 접었다는 가상의 이야기예요.', en: 'An invented story of dropping the main product because nobody bought twice, even as sales grew.' }, video_id: 'SAMPLEvid04', start: 1580 },
      { title: { ko: '후기 한 줄에서 시작된 히트', en: 'A hit that started with one review' }, summary: { ko: '고객 후기 하나를 상품 이름으로 바꿨더니 주문이 몰렸다는 가상의 사례예요.', en: 'A fictional case where one customer review became the product name and orders poured in.' }, video_id: 'SAMPLEvid17', start: 830 },
    ],
    quotes: [
      { text: '(샘플 문장) 숫자가 먼저 말하고, 저는 그걸 따라갔을 뿐이에요.', video_id: 'SAMPLEvid04', start: 340 },
      { text: '(샘플 문장) 광고 대신 고객이 사진을 찍고 싶게 만들자고 했죠.', video_id: 'SAMPLEvid17', start: 260 },
    ],
    style: { summary: { ko: '짧고 단호한 문장으로, 결론부터 말해요.', en: 'Short, firm sentences; conclusion first.' } },
    topics: [{ ko: '피벗', en: 'Pivots' }, { ko: '지표', en: 'Metrics' }, { ko: '브랜드', en: 'Brand' }],
    starters: {
      ko: ['피벗을 결정한 기준은 무엇이었나요?', '광고비 없이 어떻게 첫 히트를 만들었나요?', '팀을 어떻게 설득하셨어요?'],
      en: ['What told you it was time to pivot?', 'How did you make a hit without ads?', 'How did you bring the team along?'],
    },
    answer: {
      ko: '결론부터 말하면, 저는 재구매 숫자를 보고 결정했어요 [1].\n\n매출은 오르고 있었지만 두 번 사는 고객이 거의 없었어요. 그래서 팀에게 먼저 숫자를 보여 줬고 [2], 주력 상품을 접었죠 [3]. 그다음에는 광고 대신 고객이 자랑하고 싶은 물건을 만드는 데 집중했어요 [4].\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요.)',
      en: 'Short answer: I decided on repeat purchases [1].\n\nSales were growing, but almost nobody bought twice. So I showed the team the numbers first [2] and shut down the main product [3]. After that, instead of ads, we made things customers wanted to show off [4].\n\n(Sample mode: an invented answer from an invented person.)',
    },
  },
  {
    id: 'park-gasang',
    name: { ko: '박가상', en: 'Gasang Park' },
    aliases: [],
    company: { ko: '가상모빌리티', en: 'Gasang Mobility' },
    role: { ko: '공동창업자·CEO', en: 'Co-founder & CEO' },
    kind: 'founder',
    lang: 'ko',
    featured: true,
    videos: ['SAMPLEvid15', 'SAMPLEvid23', 'SAMPLEvid27'],
    tagline: { ko: '위기에는 줄일 것보다 지킬 것을 먼저 정한다', en: 'In a crisis, decide what to keep before what to cut' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 여행 스타트업을 거쳐 가상모빌리티를 공동 창업했고, 투자 직전의 위기와 공동창업자가 떠난 뒤의 시간을 이야기했다고 가정했어요.',
      en: 'A made-up sample person. After a travel startup, co-founded Gasang Mobility and (in this demo) talks about a crisis before a round and the time after a co-founder left.',
    },
    beliefs: [
      { text: { ko: '런웨이가 줄면 지킬 사람과 지킬 고객부터 정한다.', en: 'When runway shrinks, first decide which people and customers to keep.' }, video_id: 'SAMPLEvid15', start: 410 },
      { text: { ko: '공동창업자와의 이별도 문서로 정리해야 팀이 버틴다.', en: 'Even a co-founder split needs writing down, or the team wobbles.' }, video_id: 'SAMPLEvid23', start: 520 },
      { text: { ko: '나쁜 소식은 빨리, 전부 말한다.', en: 'Share bad news early and in full.' }, video_id: 'SAMPLEvid27', start: 610 },
      { text: { ko: '투자 유치는 마감이 아니라 체력 싸움이다.', en: 'Fundraising is a test of stamina, not a deadline.' }, video_id: 'SAMPLEvid15', start: 1730 },
    ],
    stories: [
      { title: { ko: '시리즈 A 직전의 여섯 달', en: 'Six months before the Series A' }, summary: { ko: '계약이 미뤄지며 통장이 바닥나던 시기, 급여부터 지키기로 했다는 가상의 이야기예요.', en: 'A fictional stretch where a deal slipped and cash ran low, and payroll came first.' }, video_id: 'SAMPLEvid15', start: 905 },
      { title: { ko: '공동창업자가 떠난 날', en: 'The day a co-founder left' }, summary: { ko: '역할과 지분을 정리한 문서 덕분에 팀이 흔들리지 않았다는 가상의 사례예요.', en: 'An invented case where a written split of roles and equity kept the team steady.' }, video_id: 'SAMPLEvid23', start: 1120 },
      { title: { ko: '위기 때 줄인 것과 지킨 것', en: 'What we cut, what we kept' }, summary: { ko: '사무실은 줄이고 고객 지원팀은 지켰다는 가상의 결정이에요.', en: 'A fictional call to shrink the office and keep customer support.' }, video_id: 'SAMPLEvid27', start: 880 },
    ],
    quotes: [
      { text: '(샘플 문장) 줄일 걸 고르는 것보다 지킬 걸 고르는 게 더 어려웠어요.', video_id: 'SAMPLEvid27', start: 900 },
      { text: '(샘플 문장) 나쁜 소식은 금요일 저녁이 아니라 월요일 아침에 전했어요.', video_id: 'SAMPLEvid27', start: 630 },
    ],
    style: { summary: { ko: '솔직하고 담담하게, 힘들었던 순간도 숨기지 않고 말해요.', en: 'Candid and even; does not hide the hard parts.' } },
    topics: [{ ko: '위기 관리', en: 'Crisis' }, { ko: '공동창업자', en: 'Co-founders' }, { ko: '자금', en: 'Runway' }, { ko: '팀', en: 'Team' }],
    starters: {
      ko: ['위기 때 무엇부터 줄이셨어요?', '공동창업자가 떠났을 때 팀에 어떻게 알렸나요?', '투자가 늦어질 때 어떻게 버티셨어요?'],
      en: ['What did you cut first in the crisis?', 'How did you tell the team a co-founder was leaving?', 'How did you hold on when the round was late?'],
    },
    answer: {
      ko: '저는 줄일 것보다 지킬 것을 먼저 정했어요 [1].\n\n계약이 미뤄졌을 때 가장 먼저 지킨 건 급여였어요 [2]. 사무실은 줄였지만 고객 지원팀은 그대로 뒀고요 [3]. 그리고 이 모든 걸 팀에게 숨기지 않고 빨리 말했어요 [4].\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요.)',
      en: 'I decided what to keep before what to cut [1].\n\nWhen the deal slipped, payroll was the first thing I protected [2]. We shrank the office but kept customer support [3], and I told the team all of it, early [4].\n\n(Sample mode: an invented answer from an invented person.)',
    },
  },
  {
    id: 'choi-yesi',
    name: { ko: '최예시', en: 'Yesi Choi' },
    aliases: [],
    company: { ko: '예시벤처스', en: 'Yesi Ventures' },
    role: { ko: '파트너', en: 'Partner' },
    kind: 'investor',
    lang: 'ko',
    featured: true,
    videos: ['SAMPLEvid05', 'SAMPLEvid26'],
    tagline: { ko: '투자자는 숫자보다 배우는 속도를 본다', en: 'Investors watch how fast you learn' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 예시벤처스에서 초기 투자를 맡고 있고, 시드 라운드의 거절과 첫 미팅에서 보는 것을 이야기했다고 가정했어요.',
      en: 'A made-up sample person. Leads early-stage deals at Yesi Ventures and (in this demo) talks about seed rejections and what they look for in a first meeting.',
    },
    beliefs: [
      { text: { ko: '첫 미팅에서는 지표보다 창업자가 배우는 속도를 본다.', en: 'In a first meeting, learning speed matters more than metrics.' }, video_id: 'SAMPLEvid05', start: 520 },
      { text: { ko: '거절은 투자자의 정보이지 창업자의 점수가 아니다.', en: 'A rejection tells you about the investor, not your score.' }, video_id: 'SAMPLEvid05', start: 1940 },
      { text: { ko: '좋은 피치는 문제에서 시작해 문제로 끝난다.', en: 'A good pitch starts and ends with the problem.' }, video_id: 'SAMPLEvid26', start: 760 },
    ],
    stories: [
      { title: { ko: '카페에서 끝난 첫 미팅', en: 'A first meeting that ended in a café' }, summary: { ko: '사무실 미팅이 어긋나 카페에서 이야기하다 투자를 결정했다는 가상의 이야기예요.', en: 'An invented story of a meeting moved to a café that ended in an investment.' }, video_id: 'SAMPLEvid26', start: 300 },
      { title: { ko: '거절 메일을 다시 쓴 이유', en: 'Why I rewrote my rejection emails' }, summary: { ko: '거절 이유를 구체적으로 적기 시작했다는 가상의 변화예요.', en: 'A fictional change: starting to give specific reasons when saying no.' }, video_id: 'SAMPLEvid05', start: 2600 },
    ],
    quotes: [
      { text: '(샘플 문장) 저는 숫자보다 다음 달에 뭐가 달라질지를 물어봐요.', video_id: 'SAMPLEvid05', start: 540 },
      { text: '(샘플 문장) 거절은 그날 그 투자자의 사정일 때가 많아요.', video_id: 'SAMPLEvid05', start: 1960 },
    ],
    style: { summary: { ko: '질문을 되돌려 주며, 사례를 들어 설명해요.', en: 'Answers with questions back, and explains through cases.' } },
    topics: [{ ko: '시드 투자', en: 'Seed rounds' }, { ko: '첫 미팅', en: 'First meetings' }, { ko: '거절', en: 'Rejection' }],
    starters: {
      ko: ['첫 미팅에서 무엇을 보시나요?', '거절당했을 때 창업자는 무엇을 해야 하나요?', '좋은 피치의 조건은 뭔가요?'],
      en: ['What do you look for in a first meeting?', 'What should a founder do after a rejection?', 'What makes a good pitch?'],
    },
    answer: {
      ko: '저는 첫 미팅에서 숫자보다 배우는 속도를 봐요 [1].\n\n지난달과 이번 달 사이에 무엇을 배웠고 무엇을 바꿨는지 물어보죠 [2]. 거절을 받았다면 그건 그날 그 투자자의 사정일 때가 많아요 [3]. 그리고 좋은 피치는 문제에서 시작해서 문제로 끝나요 [4].\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요. 투자 조언이 아니에요.)',
      en: 'In a first meeting I look at how fast you learn more than at the numbers [1].\n\nI ask what changed between last month and this month [2]. A rejection is often about that investor that day [3]. And a good pitch starts and ends with the problem [4].\n\n(Sample mode: an invented answer from an invented person. Not investment advice.)',
    },
  },
  {
    id: 'alex-sample',
    name: { ko: '알렉스 샘플', en: 'Alex Sample' },
    aliases: ['Alex'],
    company: { ko: '플레이스홀더', en: 'Placeholder Inc.' },
    role: { ko: '창업자·CEO', en: 'Founder & CEO' },
    kind: 'founder',
    lang: 'en',
    featured: true,
    videos: ['SAMPLEvid06', 'SAMPLEvid07', 'SAMPLEvid22'],
    tagline: { ko: '코드보다 사용자와의 대화를 먼저', en: 'Talk to users before you write code' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 플레이스홀더를 세워 소비자 앱을 만들었고, 첫 유료 사용자와 피벗, 첫 100만 사용자까지의 과정을 영어로 이야기했다고 가정했어요.',
      en: 'A made-up sample person. Founded Placeholder Inc., a consumer app, and (in this demo) talks in English about first paying users, a pivot and the first million users.',
    },
    beliefs: [
      { text: { ko: '코드를 쓰기 전에 사용자 스무 명과 이야기한다.', en: 'Talk to twenty users before writing code.' }, video_id: 'SAMPLEvid06', start: 140 },
      { text: { ko: '리텐션 곡선이 평평해지지 않으면 성장은 의미가 없다.', en: "If retention doesn't flatten, growth means nothing." }, video_id: 'SAMPLEvid07', start: 455 },
      { text: { ko: '입소문은 만드는 게 아니라 제품이 버는 것이다.', en: 'Word of mouth is earned by the product, not engineered.' }, video_id: 'SAMPLEvid22', start: 820 },
    ],
    stories: [
      { title: { ko: '첫 유료 사용자 열 명', en: 'The first ten paying users' }, summary: { ko: '직접 메일을 보내 첫 유료 사용자 열 명을 모았다는 가상의 이야기예요.', en: 'An invented story of emailing people one by one to get ten paying users.' }, video_id: 'SAMPLEvid06', start: 390 },
      { title: { ko: '지표가 피벗을 말한 날', en: 'When the metrics said pivot' }, summary: { ko: '리텐션 그래프를 보고 기능 하나만 남기기로 했다는 가상의 결정이에요.', en: 'A fictional call to keep a single feature after reading the retention curve.' }, video_id: 'SAMPLEvid07', start: 980 },
    ],
    quotes: [
      { text: '(Sample line) I wrote zero code for the first month. I just listened.', video_id: 'SAMPLEvid06', start: 150 },
      { text: "(Sample line) The curve didn't lie, so we cut everything but one feature.", video_id: 'SAMPLEvid07', start: 1000 },
    ],
    style: { summary: { ko: '가볍고 빠른 말투로, 짧은 일화를 곁들여 말해요.', en: 'Quick and light, with short anecdotes.' } },
    topics: [{ ko: '첫 사용자', en: 'First users' }, { ko: '피벗', en: 'Pivots' }, { ko: '성장', en: 'Growth' }],
    starters: {
      ko: ['첫 유료 사용자는 어떻게 모았나요?', '리텐션을 보고 무엇을 바꾸셨어요?', '입소문은 어떻게 시작됐나요?'],
      en: ['How did you get your first paying users?', 'What did the retention curve make you change?', 'How did word of mouth start?'],
    },
    answer: {
      ko: '저는 첫 달에 코드를 거의 쓰지 않았어요. 사용자와 이야기만 했죠 [1].\n\n그다음 한 명씩 메일을 보내 첫 유료 사용자 열 명을 모았어요 [2]. 리텐션 곡선이 평평해지지 않는 걸 보고는 기능 하나만 남겼고요 [3]. 입소문은 그 뒤에 제품이 스스로 벌어 왔어요 [4].\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요. 영어 인터뷰를 한국어로 옮긴 것으로 가정했어요.)',
      en: 'I barely wrote code in the first month. I just talked to users [1].\n\nThen I emailed people one by one until ten of them paid [2]. When the retention curve wouldn’t flatten, we kept a single feature [3]. Word of mouth came later, and the product earned it [4].\n\n(Sample mode: an invented answer from an invented person.)',
    },
  },
  {
    id: 'jamie-mock',
    name: { ko: '제이미 목', en: 'Jamie Mock' },
    aliases: ['Jamie'],
    company: { ko: '목업 캐피털', en: 'Mockup Capital' },
    role: { ko: '제너럴 파트너', en: 'General Partner' },
    kind: 'investor',
    lang: 'en',
    featured: true,
    videos: ['SAMPLEvid09', 'SAMPLEvid25'],
    tagline: { ko: '꼭 필요할 때가 아니라 할 수 있을 때 투자를 받는다', en: 'Raise when you can, not when you must' },
    bio: {
      ko: '지어낸 샘플 인물이에요. 목업 캐피털의 파트너로, 투자 유치에서 저지른 실수와 이사회 운영을 영어로 이야기했다고 가정했어요.',
      en: 'A made-up sample person. A partner at Mockup Capital who (in this demo) talks in English about fundraising mistakes and running a board.',
    },
    beliefs: [
      { text: { ko: '꼭 필요할 때가 아니라 할 수 있을 때 투자를 받는다.', en: 'Raise when you can, not when you must.' }, video_id: 'SAMPLEvid09', start: 260 },
      { text: { ko: '이사회에는 좋은 소식보다 결정할 일을 가져간다.', en: 'Bring decisions to the board, not just good news.' }, video_id: 'SAMPLEvid25', start: 380 },
      { text: { ko: '투자 조건의 작은 문구가 나중에 가장 비싸다.', en: 'The small print in a term sheet ends up the most expensive part.' }, video_id: 'SAMPLEvid09', start: 1650 },
    ],
    stories: [
      { title: { ko: '석 달 늦은 라운드', en: 'A round three months late' }, summary: { ko: '자금이 바닥난 뒤에 투자를 시작해 협상력을 잃었다는 가상의 회고예요.', en: 'A fictional post-mortem of starting a raise only after cash ran out, and losing leverage.' }, video_id: 'SAMPLEvid09', start: 720 },
      { title: { ko: '조용했던 이사회', en: 'The quiet board meeting' }, summary: { ko: '보고만 하던 이사회를 결정하는 자리로 바꿨다는 가상의 사례예요.', en: 'An invented case of turning a reporting board into a deciding one.' }, video_id: 'SAMPLEvid25', start: 900 },
    ],
    quotes: [
      { text: '(Sample line) We started raising with two months of cash. Never again.', video_id: 'SAMPLEvid09', start: 740 },
      { text: '(Sample line) A board that only hears good news is a very expensive audience.', video_id: 'SAMPLEvid25', start: 400 },
    ],
    style: { summary: { ko: '건조한 유머를 섞어, 실수를 숨기지 않고 말해요.', en: 'Dry humour; open about mistakes.' } },
    topics: [{ ko: '투자 유치', en: 'Fundraising' }, { ko: '이사회', en: 'Boards' }, { ko: '투자 조건', en: 'Term sheets' }],
    starters: {
      ko: ['투자 유치에서 가장 큰 실수는 뭐였나요?', '이사회에는 무엇을 가져가야 하나요?', '투자 조건에서 무엇을 조심해야 하나요?'],
      en: ['What was your biggest fundraising mistake?', 'What should you bring to a board meeting?', 'What should founders watch in a term sheet?'],
    },
    answer: {
      ko: '제 가장 큰 실수는 돈이 바닥날 무렵에야 투자를 받으러 나섰던 거예요 [1].\n\n그래서 지금은 꼭 필요할 때가 아니라 할 수 있을 때 받으라고 말해요 [2]. 조건서의 작은 문구도 나중에 가장 비싸게 돌아왔고요 [3]. 이사회에는 좋은 소식보다 결정할 일을 가져가세요 [4].\n\n(샘플 모드: 지어낸 인물의 지어낸 답변이에요. 투자 조언이 아니에요.)',
      en: 'My biggest mistake was starting to raise when cash was nearly gone [1].\n\nSo now I say: raise when you can, not when you must [2]. The small print in the term sheet cost the most later [3]. And bring decisions to your board, not just good news [4].\n\n(Sample mode: an invented answer from an invented person. Not investment advice.)',
    },
  },
];
