# server — 검색·답변 API

`docs/API.md` 규격을 구현한 FastAPI 서버와 인덱싱 스크립트입니다.

| 파일 | 내용 |
|---|---|
| `ingest.py` | 전사본·메타를 읽어 인덱스를 만듭니다. 다시 돌리면 바뀐 구간만 새로 임베딩합니다. |
| `eo_search/parse.py` | 전사본 파싱, 45~90초 구간 나누기 |
| `eo_search/textproc.py` | Kiwi 형태소 분석(FTS5용), 질문 언어 판별 |
| `eo_search/index.py` | SQLite FTS5 + 밀집 벡터 저장, RRF 결합, 영상별 중복 제거 |
| `eo_search/llm.py` | 프롬프트(답변·후속 질문·검색어 재작성·단어 교정), OpenAI 호환 호출(시간 제한·재시도·회로 차단기) |
| `eo_search/resilience.py` | 회로 차단기, 대기열 상한이 있는 동시 실행 제한(`SlotGate`), LRU |
| `eo_search/guard.py` | 답변 스트림 가드(가나·한자·번역 안 된 영어 교정, 범위 밖 인용 삭제, 원문 복사 차단) |
| `eo_search/verify.py` | 답변 사후 검증(인용 범위·근거 없음·원문 복사 비율·언어·번역 안 된 영어), 저장 여부와 `quality` 판정 |
| `eo_search/rerank.py` | 선택 기능: 크로스 인코더 재순위(기본 꺼짐) |
| `eo_search/catalog.py` | 영상 목록·제목 검색·자동완성(인덱스를 읽을 때 만듦, 재색인 불필요) |
| `eo_search/store.py` | 같은 질문 답변 캐시(메모리), 공유 링크·대화 스레드 저장(`STATE_DIR`의 SQLite, 스키마 자동 이전) |
| `eo_search/api.py` | `docs/API.md`의 모든 엔드포인트, CORS, 요청 수 제한, 오류 형식, SSE, 요청 ID·접근 로그 |
| `eo_search/personas.py` | "CEO와 대화" 페르소나 목록: `PERSONA_DIR`의 people.json·프로필(+override)을 읽어 검증하고, 갤러리 검색·정렬과 공개용 카드·상세를 만듦 |
| `eo_search/persona_prompts.py` | 페르소나 답변·후속 질문·근거 없음 문구, 프로필 빌드(extract·reduce·validate) 프롬프트와 페르소나 답변 검증 |
| `personas_build.py` | 페르소나 프로필을 오프라인으로 만드는 CLI (아래 "프로필 만들기") |
| `eval/` | 답변 품질 평가 하네스와 골든셋 (`docs/PROMPT-REVIEW.md`) |
| `tests/` | 지어낸 문장으로 만든 픽스처와 테스트 |

## 검색 방식

- **구간:** 타임스탬프 문단을 이어 붙여 45~90초 단위로 자릅니다. 끝 시각은 다음 문단 시작 시각이고, 마지막 문단은 영상 길이까지입니다. 앞 문단의 끝 160자 정도를 어휘 색인에만 겹쳐 넣습니다.
- **어휘 검색:** Kiwi로 뽑은 형태소를 FTS5(`porter unicode61`)에 넣고 BM25로 순위를 매깁니다. 두 글자 한국어 이름도 찾을 수 있습니다.
- **의미 검색:** `BAAI/bge-m3`(CPU) 정규화 벡터의 내적. 한국어 질문으로 영어 영상을 찾을 수 있고, 반대도 됩니다.
- **결합:** RRF(k=60)로 합친 뒤, 같은 영상에서 이미 고른 구간과 붙어 있는 구간은 빼고 같은 영상의 두 번째 구간은 점수를 깎습니다. 영상 하나당 최대 2개입니다.
- **필터·정렬·페이지:** 채널과 게시일(`from`, `to`) 필터는 두 검색 다리 모두에 적용합니다. 질의마다 후보 200개(다리마다 상위 400개를 RRF로 합친 뒤 위 규칙으로 고른 것)를 한 번 만들어 캐시하고, 페이지는 그 조각입니다. 그래서 `total`이 정확하고 페이지끼리 겹치지 않습니다. 날짜순 정렬도 이 200개 안에서 합니다. `group=video`는 상위 후보 200개에 나온 영상을 묶고 영상마다 장면을 최대 3개 붙입니다.
- **의미 검색 장애:** 임베딩 모델이 실패하면 500 대신 어휘 검색만으로 답하고 경고를 남깁니다(1분에 한 번). `/api/ready`의 `search`가 `degraded`가 되고, 모델이 돌아오면 바로 `ok`로 돌아옵니다.
- **재순위(선택):** `RERANK=true`이면 RRF 상위 `RERANK_TOP_N`개를 크로스 인코더로 다시 매깁니다. CPU 서버에서는 느려서 기본으로 끕니다(아래 측정값).
- **답변:** 질문 언어(한국어/영어)로 쓰고, 출처를 `[n]`으로 인용합니다. 전사본은 지시문이 아닌 인용 자료로만 다루며, 근거가 없으면 없다고 답합니다.
- **후속 질문:** `history`가 오면 짧은 LLM 호출(최대 `LLM_REWRITE_TIMEOUT`초)로 질문을 독립된 검색어로 바꿔 검색합니다. 실패하면 원래 질문으로 검색합니다. 답변이 끝나면 후속 질문 3개를 만듭니다(최대 `LLM_FOLLOWUPS_TIMEOUT`초, 실패하면 이벤트를 보내지 않음).
- **언어 넘나드는 검색:** 영어 질문(`EXPAND_LANGS`)은 짧은 LLM 호출(최대 `LLM_EXPAND_TIMEOUT`초)로 핵심어를 한국어로 옮겨 검색어에 덧붙입니다(예: Toss → 토스). 검색에만 쓰고 `meta.search_q`는 원래 검색어를 그대로 보여 줍니다. LLM 대기열이 차 있거나 실패하면 건너뜁니다. 비용: 캐시되지 않은 영어 질문마다 LLM 호출이 하나 늘고(LLM 자리를 잠깐 씀), 측정에서 첫 토큰이 약 0.3초 늦어졌습니다. 확장을 건너뛴 답변은 캐시하지 않습니다. 끄려면 `EXPAND_LANGS=` 또는 `LLM_EXPAND_TIMEOUT=0`.
- **답변 검증:** 스트림이 끝나면 `verify.py`가 인용 범위, 근거 유무, 원문 복사 비율, 언어를 확인해 `quality` 이벤트를 보냅니다. 근거가 없는 답(`no_evidence`)과 인용이 없거나 언어가 맞지 않는 답은 저장·캐시하지 않습니다.
- **문자 가드:** 한국어 답변에 일본어 가나나 한자가 섞이지 않게 프롬프트로 막고(temperature 0.3), 스트림에서는 지금 쓰고 있는 단어 하나만 붙잡아 둡니다. 다 쓴 단어에 출처나 질문에 없는 가나·한자가 있으면 짧은 LLM 호출로 그 단어만 고치고, 실패하면 그 글자를 지웁니다. 답변 하나당 교정 호출은 최대 3번입니다.
- **원문 옮기기 방지:** 프롬프트에서 직접 인용을 15단어 안팎으로 제한하고, 발췌는 구간당 900자까지만 넘깁니다. 스트림에서는 답변을 단어 단위로 출처 자막과 맞춰 보고(글자·숫자만 비교, 20자 조각), 연속 일치가 약 80자(공백·문장부호 포함 약 100자)를 넘으면 그 뒤로 이어지는 일치 단어는 내보내지 않고 "…" 하나로 바꿉니다. 이런 답변은 저장·캐시하지 않습니다.
- **이력:** `history`는 이전 답변의 `answer_id`로 받고, 서버가 저장해 둔 질문과 답변을 문맥으로 씁니다. v1 형식(`q`, `a`)도 받지만 그때는 클라이언트가 보낸 글이 섞이므로 답변을 저장·캐시하지 않습니다.
- **캐시와 공유:** 이력 없는 같은 질문·필터는 `ANSWER_CACHE_TTL`초 동안 메모리에서 바로 줍니다. 끝까지 만든 답변(출처가 있고, 이력이 `answer_id` 형식이거나 없고, 원문을 길게 옮기지 않은 것)은 `STATE_DIR/answers.sqlite`에 30일 동안 두고 `/api/answers/{id}`로 돌려줍니다. 요청자 IP는 저장하지 않습니다. `STATE_DIR`이 비어 있거나 쓸 수 없으면 공유를 끕니다(`/api/meta`의 `features.share`).

## CEO와 대화 (페르소나)

EO 영상에 나온 창업가·대표·투자자를 골라, 그 사람이 인터뷰에서 한 말만으로 AI가 재구성한 대화를 나누는 기능입니다. 규격은 `docs/API.md`의 "v4 추가 사항"에 있습니다.

- **데이터:** `PERSONA_DIR`(컨테이너 안 `/personas`, 호스트 `EO_PERSONA_DIR`, 기본 `./personas`)에 `people.json`과 `profiles/{id}.json`을 둡니다. 손으로 고친 내용은 `profiles/{id}.override.json`에 같은 키로 적으면 읽을 때 덮어씁니다(객체는 합치고 배열은 통째로 바꿉니다). 빌드 중간 결과(창마다 뽑은 메모)는 따로 `PERSONA_WORK_DIR`(호스트 `EO_PERSONA_WORK_DIR`, 기본 `./personas-work`)에 쌓이고 빌드 컨테이너만 마운트합니다. 둘 다 인터뷰에서 뽑은 내용이므로 서버에만 두고 레포에 올리지 않습니다(`.gitignore`).
- **API 쪽:** 시작할 때 한 번 읽습니다. 폴더가 없거나 비어 있으면 기능만 꺼지고 나머지는 그대로 돕니다. 데이터를 다시 만든 뒤에는 `docker compose restart eo-search-api`. API 컨테이너는 이 폴더를 읽기 전용으로 마운트합니다.
- **읽을 때 다시 확인하는 것:** ID 형식(`^[a-z0-9-]{2,48}$`, `people.json`에 있는 ID로만 프로필 경로를 만듭니다), 파일 크기, 인용 6개·120자 제한, 인용과 재생 버튼이 그 사람 영상을 가리키는지. 말투 지침(`style.voice`, `do`, `dont`)은 프롬프트에만 쓰고 API로 내보내지 않습니다.
- **검색:** 그 사람이 주인공인 영상과 프로필 `source_videos`의 영상으로만 좁혀(잠깐 나온 영상은 빼고, 다른 사람 말을 그 사람 말로 착각하지 않게 합니다) `PERSONA_K`(기본 8)개 구간을 고르고, 영상 하나에서 최대 `PERSONA_MAX_PER_VIDEO`(기본 4)개까지 씁니다. 질문 언어와 그 사람이 인터뷰한 언어가 다르면 검색어를 그 언어로 넓힙니다.
- **`/api/ask`와 다른 점:** 이력은 `answer_id`만 받습니다(v1 `q`·`a` 형식은 400). 페르소나 규칙 위반, 근거 없는 숫자, 검증 실패가 있는 답은 보여 주기만 하고 저장·캐시하지 않습니다. 저장된 페르소나 답변을 `/api/answers`·`/api/threads`로 줄 때는 안내 문구(`disclaimer`)를 붙입니다. `PERSONA_K`는 12를 넘지 않습니다.
- **그 밖에는 `/api/ask`와 같습니다:** 요청 수 제한, 동시 진행 한도, LLM 대기열, 회로 차단기, 연결 끊김 시 취소, 캐시(페르소나 ID와 프롬프트 버전 포함), 저장(`persona_id` 열), 후속 질문, 답변 검증과 문자 가드.

### 프로필 만들기 (`personas_build.py`)

`people.json`을 먼저 `EO_PERSONA_DIR`에 두고, 컨테이너 사용자(`EO_UID`)가 그 폴더에 쓸 수 있게 해 둡니다.

```bash
docker compose --profile personas run --rm personas-build                  # 없거나 오래된 프로필만
docker compose --profile personas run --rm personas-build --only id1,id2   # 이 사람들만
docker compose --profile personas run --rm personas-build --limit 5        # 이번에는 5명까지
docker compose --profile personas run --rm personas-build --force          # 최신이어도 다시
docker compose --profile personas run --rm personas-build --dry-run        # 만들 대상만 보기(LLM 호출 없음)
```

- 사람마다 주인공 영상의 전사본 구간을 색인(읽기 전용)에서 읽어 약 6,000자 창으로 나누고, 창마다 메모를 뽑은 뒤(extract) 한 사람 프로필로 합치고(reduce), 같은 주인공 영상의 전사본과 맞춰 봅니다(validate: 인용이 그 시각 근처에 실제로 있는지, 영상 ID가 그 사람 것인지, 길이·개수). 최소 요건에 못 미치면 합치기를 한 번 더 하고 그래도 모자라면 파일을 쓰지 않습니다.
- 파일은 임시 파일에 쓴 뒤 이름을 바꿔 한 번에 바꿉니다. 프롬프트 버전과 원본 영상이 같은 프로필은 건너뜁니다. 창별 메모는 창 하나가 끝날 때마다 `PERSONA_WORK_DIR/{id}.extracts.json`에 저장하므로, 중간에 끊겨도 다음 실행에서 남은 창만 다시 뽑습니다.
- 창의 40%를 넘게 실패했거나 성공한 창이 2개 미만이면(창이 1개뿐이면 그 1개) 프로필을 쓰지 않고 실패로 셉니다. 성공한 창의 메모는 남아 있어 다음 실행에서는 실패한 창만 다시 시도합니다.
- `--only`에 넣은 ID 가운데 대상이 아니거나 `people.json`에 없는 ID는 로그에 개수와 함께 알립니다.
- 예전 배치의 메모가 `EO_PERSONA_DIR/work/`에 남아 있으면 `EO_PERSONA_WORK_DIR`로 옮겨 두세요(`mv personas/work/* personas-work/`). 다음 실행이 그대로 이어서 씁니다. API 컨테이너는 이제 이 메모를 볼 수 없습니다.
- 운영 중인 LLM을 같이 쓰므로 동시 호출은 기본 2개이고 3개를 넘길 수 없습니다(`--concurrency`). 호출이 실패하면 두 번까지 다시 시도하고, 회로 차단기가 열리면 닫힐 때까지 기다립니다.
- 로그에는 사람 ID와 개수만 남깁니다. 전사본이나 프로필 내용은 남기지 않습니다.
- 빌드 컨테이너는 `EO_PERSONA_DIR`와 `EO_PERSONA_WORK_DIR`만 쓰기로, 색인은 읽기 전용으로 마운트합니다(`init`, `pids_limit` 포함).

## 측정값 (CPU 10 vCPU·11 GB 서버, 2026-12)

| 항목 | 값 |
|---|---|
| 검색 `/api/search` (새 질의, k=10) | p50 약 210 ms, 같은 질의 다시 요청 시 수 ms |
| 질문 `/api/ask` 첫 토큰 | p50 약 0.8초(이력 있으면 검색어 재작성으로 +0.7초 안팎) |
| 질문 `done`까지(후속 질문 포함) | p50 약 5.4초 |
| 재순위 `bge-reranker-v2-m3`, 후보 30개 | 최대 길이 256: p50 18.9초 / 512: 26.6초, 후보 15개·320: 11.9초 → 기본 꺼짐 |
| 한국어 답변 가나·한자 섞임(질문 4개 × 15회) | 이전 프롬프트 2/60(3.3%), 새 프롬프트 1/60(1.7%), 가드 적용 후 0/60 |

## 설정

모든 환경별 값은 환경변수로 받습니다. `.env.example`을 `.env`로 복사해 채우고 `chmod 600` 합니다. `.env`는 커밋하지 않습니다.

## 실행 (docker compose)

데이터는 `EO_DATA_DIR` 아래에 채널별로 둡니다.

```
<EO_DATA_DIR>/eo_korea/transcripts_edited/*.md
<EO_DATA_DIR>/eo_korea/meta/<VIDEO_ID>.info.json
<EO_DATA_DIR>/eo_global/transcripts_edited/*.md
<EO_DATA_DIR>/eo_global/meta/<VIDEO_ID>.info.json
```

```bash
docker compose build
docker compose --profile ingest run --rm ingest     # 인덱스 생성(처음에는 모델도 내려받음)
docker compose up -d eo-search-api                  # 127.0.0.1:${EO_HOST_PORT} 에만 열림
curl -s http://127.0.0.1:${EO_HOST_PORT}/api/health
```

- `STATE_DIR`(`EO_STATE_DIR`, 기본 `./state`)은 컨테이너 사용자(`EO_UID`)가 쓸 수 있어야 합니다. 인덱스 폴더는 읽기 전용으로 마운트합니다.
- 인덱스를 다시 만든 뒤에는 `docker compose restart eo-search-api`로 새 인덱스를 읽게 합니다.
- 컴포즈 네트워크 안에서는 `http://eo-search-api:8000`으로 접근합니다. 같은 프로젝트의 `cloudflared` 서비스가 이 주소로 Cloudflare Tunnel을 연결합니다. 토큰 파일 경로는 `.env`의 `TUNNEL_ENV_FILE`로 지정하고, 파일 권한은 600으로 둡니다. 실행은 `docker compose up -d eo-search-api cloudflared`.
- CPU에서 bge-m3 임베딩은 느립니다(코어 6개 기준 초당 1~2구간, 1만 6천 구간이면 몇 시간). GPU가 있는 곳에서 `EMBED_DEVICE=cuda`로 `ingest.py`를 돌린 뒤 `index/`를 통째로 옮겨도 됩니다. 중간에 끊겨도 `embcache/`에 저장된 데까지는 다시 계산하지 않습니다.

## 테스트

```bash
pip install -r requirements-dev.txt   # 가짜 임베더와 가짜 LLM을 써서 torch 없이 돕니다
pytest -q tests
# 또는: uv run --with-requirements requirements-dev.txt python -m pytest -q tests
```

## 운영 메모

- 요청 수 제한은 IP별로 질문 분당 10회, 검색(장면 찾기 포함) 분당 60회, 그 밖의 GET은 엔드포인트 묶음(meta, videos, answers·threads)마다 분당 60회, 자동완성은 분당 120회입니다(`RATE_*`). 넘으면 `429`와 `Retry-After`(다음 요청까지 남은 초)를 줍니다. `/api/health`는 제한하지 않고, `/api/ready`는 루프백(컨테이너 healthcheck)을 빼고 분당 `RATE_READY_PER_MIN`(기본 30)회입니다. 질문은 전체 합계도 분당 `RATE_ASK_GLOBAL_PER_MIN`(기본 120)회로 묶습니다. 이 전체 한도는 실제로 처리할 질문에만 쓰고, `busy`나 동시 진행 한도로 거절한 요청에는 쓰지 않습니다. 한 클라이언트가 동시에 진행할 수 있는 질문은 `ASK_MAX_INFLIGHT_PER_CLIENT`(기본 2)개, 검색은 `SEARCH_MAX_INFLIGHT_PER_CLIENT`(기본 4)개이며 넘으면 `429`입니다(0이면 끔). IPv6는 /64 단위로 셉니다. 제한기는 최대 `RATE_MAX_KEYS`개 항목만 기억합니다.
- 재작성·답변·후속 질문 호출은 모두 `LLM_CONCURRENCY`개 자리를 나눠 씁니다. 재작성과 후속 질문은 `LLM_AUX_QUEUE_TIMEOUT`초 안에 자리가 안 나면 건너뜁니다. 단어 교정 호출은 답변이 자리를 잡고 있는 동안에만, 답변당 최대 3번 합니다.
- `TRUST_CF_CONNECTING_IP=true`이면(기본 꺼짐) `TRUSTED_PROXIES`(기본 `private`: 루프백·사설망)에서 온 요청에 한해 `CF-Connecting-IP` 헤더를 클라이언트 IP로 씁니다. Cloudflare 터널을 거친 요청만 들어오는 경우에만 켭니다.
- LLM 동시 호출은 `LLM_CONCURRENCY`(기본 3)개로 묶습니다. 기다리는 답변이 `LLM_MAX_QUEUE`개를 넘거나 예상 대기가 `LLM_QUEUE_TIMEOUT`초를 넘으면 스트림을 열기 전에 `503 busy`와 `Retry-After`를 줍니다. 줄을 섰다가 `LLM_QUEUE_TIMEOUT`초 안에 자리가 안 나면 출처를 보낸 뒤 SSE `error`(`busy`, `retry_after`)를 보냅니다.
- LLM 시간 제한: 연결 `LLM_CONNECT_TIMEOUT`, 첫 토큰 `LLM_FIRST_TOKEN_TIMEOUT`, 토큰 사이 `LLM_READ_TIMEOUT`, 전체 `LLM_TOTAL_TIMEOUT`. 첫 토큰 제한에는 응답 헤더를 기다리는 시간도 들어갑니다. 토큰을 하나도 보내지 않은 상태에서 빨리 실패한 경우(연결 거부·끊김, 429/5xx)만 한 번 다시 시도합니다. 연속 `LLM_BREAKER_FAILURES`번 실패하면 회로 차단기가 열려 `LLM_BREAKER_RESET`초 동안 LLM을 부르지 않고 출처 뒤에 `llm_unavailable`(`retry_after` 포함)을 바로 보냅니다. 그 뒤 한 요청(probe)으로 상태를 확인하고, 그 요청의 결과만 차단기를 닫거나 다시 엽니다.
- 회로 차단기가 세는 실패는 LLM 서버 상태를 알려 주는 것뿐입니다: 연결 오류, 5xx, 429, 401/403, 빈 스트림이나 형식이 깨진 스트림, 첫 토큰·토큰 사이 시간 초과. 요청마다 다른 실패는 세지 않습니다: 그 밖의 4xx(문맥 길이 초과, 콘텐츠 필터 등), 스트림 안의 오류 이벤트, 전체 시간 초과(답변 길이에 따라 다름), 짧은 보조 호출이 자기 시간 안에 못 끝난 경우, 우리 쪽 연결 풀이 가득 찬 경우. 한 클라이언트가 일부러 실패하는 요청을 보내 모두의 LLM을 막을 수 없게 하려는 것입니다.
- 클라이언트가 연결을 끊으면 답변 생성 작업을 취소합니다. LLM 응답 스트림을 닫고 자리를 바로 돌려줍니다. 기다리거나 생성하는 동안에는 `SSE_PING_INTERVAL`초(기본 10)마다 `: ping` 주석을 보냅니다.
- 검색은 작업 스레드에서 최대 `SEARCH_CONCURRENCY`개만 동시에 돌고, 나머지는 `SEARCH_MAX_QUEUE`개까지 기다립니다. 넘치거나 `SEARCH_QUEUE_TIMEOUT`초를 넘기면 `503 busy`입니다.
- `GET /api/ready`는 색인·저장소·LLM 상태를 알려 줍니다(내부 주소·모델 이름 없음). 색인·저장소 점검은 2초에 한 번만 하고 그 사이에는 마지막 결과를 씁니다. `llm`은 `ok`/`down`(차단기 열림)만 보여 주고 대기열 상태는 드러내지 않습니다. 컨테이너 healthcheck가 이 주소를 씁니다. LLM이 내려가도 검색은 되므로 `ok`는 `true`일 수 있습니다.
- 공유 답변 DB(`answers.sqlite`)는 WAL, `busy_timeout` 5초로 엽니다. 시작할 때 스키마를 자동으로 올립니다(v3: `parent_id`, `turn` 열, v4: 검증 결과 `quality` 열, v5: 대화 공유 ID 표 `thread_shares`, v6: 소유자 키 해시 `owner_hash` 열, v7: 페르소나 답변의 `persona_id` 열 추가. 기존 행 유지, 여러 번 돌려도 같음). 답변 ID로는 그 답변만 볼 수 있고, 대화 전체는 `POST /api/threads`로 발급한 공유 ID로만 엽니다. 발급은 답변을 물은 브라우저의 소유자 키(`owner_key`, 해시만 저장, `OWNER_KEY_PEPPER`로 서버 비밀값을 섞을 수 있음)가 맞을 때만 하고, 스레드는 같은 소유자의 턴까지만 보여 줍니다. 만료된 답변은 `STORE_PURGE_INTERVAL`초마다 지웁니다.
- 색인 DB 연결은 작은 풀에서 쿼리마다 빌려 쓰고 돌려줍니다(쉬는 연결은 최대 16개). 작업 스레드가 생겼다 사라져도 연결이 쌓이지 않습니다. 문법 오류가 아닌 DB 오류는 로그에 남기고(1분에 한 번), 그 검색은 `degraded`로 보고 캐시하지 않습니다.
- 종료할 때(lifespan) 정리 작업을 멈추고 LLM 클라이언트, 저장소, 색인 연결을 닫습니다. 열린 답변 스트림은 uvicorn이 최대 15초 기다립니다.
- POST 본문은 `MAX_BODY_BYTES`(기본 16 KB) 이하여야 하고 `Content-Length`가 있어야 합니다(없으면 411, 넘으면 413).
- 전사본은 저작물이므로 어떤 엔드포인트도 원문 전체를 주지 않습니다. 발췌는 약 300자 스니펫뿐이고, `/api/videos/*`는 제목·채널·날짜·길이와 장면 스니펫만 줍니다.
- 오류 메시지에는 내부 정보를 넣지 않습니다. 자세한 내용은 서버 로그에만 남깁니다. 모든 응답에 `X-Request-Id`를 붙이고 오류 본문과 SSE `error`에도 `request_id`를 넣습니다. 접근 로그는 요청마다 한 줄이며 요청 ID, 경로 틀(예: `/api/answers/{answer_id}`), 상태, 지연, 캐시 적중, 첫 토큰 시간만 적습니다. 클라이언트 IP, 질문·검색어, LLM 주소와 키는 남기지 않습니다.
- 전사본 원문과 인덱스(`data/`, `index/`, `models/`)는 서버에만 둡니다.
