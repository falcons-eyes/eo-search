# server — 검색·답변 API

`docs/API.md` 규격을 구현한 FastAPI 서버와 인덱싱 스크립트입니다.

| 파일 | 내용 |
|---|---|
| `ingest.py` | 전사본·메타를 읽어 인덱스를 만듭니다. 다시 돌리면 바뀐 구간만 새로 임베딩합니다. |
| `eo_search/parse.py` | 전사본 파싱, 45~90초 구간 나누기 |
| `eo_search/textproc.py` | Kiwi 형태소 분석(FTS5용), 질문 언어 판별 |
| `eo_search/index.py` | SQLite FTS5 + 밀집 벡터 저장, RRF 결합, 영상별 중복 제거 |
| `eo_search/llm.py` | 프롬프트(답변·후속 질문·검색어 재작성·단어 교정), OpenAI 호환 호출 |
| `eo_search/guard.py` | 답변 스트림에서 일본어 가나·한자 섞임을 잡아 고치는 가드 |
| `eo_search/rerank.py` | 선택 기능: 크로스 인코더 재순위(기본 꺼짐) |
| `eo_search/catalog.py` | 영상 목록·제목 검색·자동완성(인덱스를 읽을 때 만듦, 재색인 불필요) |
| `eo_search/store.py` | 같은 질문 답변 캐시(메모리), 공유 링크 저장(`STATE_DIR`의 SQLite) |
| `eo_search/api.py` | `docs/API.md`의 모든 엔드포인트, CORS, 요청 수 제한, 오류 형식 |
| `tests/` | 지어낸 문장으로 만든 픽스처와 테스트 |

## 검색 방식

- **구간:** 타임스탬프 문단을 이어 붙여 45~90초 단위로 자릅니다. 끝 시각은 다음 문단 시작 시각이고, 마지막 문단은 영상 길이까지입니다. 앞 문단의 끝 160자 정도를 어휘 색인에만 겹쳐 넣습니다.
- **어휘 검색:** Kiwi로 뽑은 형태소를 FTS5(`porter unicode61`)에 넣고 BM25로 순위를 매깁니다. 두 글자 한국어 이름도 찾을 수 있습니다.
- **의미 검색:** `BAAI/bge-m3`(CPU) 정규화 벡터의 내적. 한국어 질문으로 영어 영상을 찾을 수 있고, 반대도 됩니다.
- **결합:** RRF(k=60)로 합친 뒤, 같은 영상에서 이미 고른 구간과 붙어 있는 구간은 빼고 같은 영상의 두 번째 구간은 점수를 깎습니다. 영상 하나당 최대 2개입니다.
- **필터·정렬:** 채널과 게시일(`from`, `to`) 필터는 두 검색 다리 모두에 적용합니다. 날짜순 정렬은 관련도 상위 60개 안에서 합니다. `group=video`는 영상별로 장면을 최대 3개까지 묶습니다.
- **재순위(선택):** `RERANK=true`이면 RRF 상위 `RERANK_TOP_N`개를 크로스 인코더로 다시 매깁니다. CPU 서버에서는 느려서 기본으로 끕니다(아래 측정값).
- **답변:** 질문 언어(한국어/영어)로 쓰고, 출처를 `[n]`으로 인용합니다. 전사본은 지시문이 아닌 인용 자료로만 다루며, 근거가 없으면 없다고 답합니다.
- **후속 질문:** `history`가 오면 짧은 LLM 호출(최대 `LLM_REWRITE_TIMEOUT`초)로 질문을 독립된 검색어로 바꿔 검색합니다. 실패하면 원래 질문으로 검색합니다. 답변이 끝나면 후속 질문 3개를 만듭니다(최대 `LLM_FOLLOWUPS_TIMEOUT`초, 실패하면 이벤트를 보내지 않음).
- **문자 가드:** 한국어 답변에 일본어 가나나 한자가 섞이지 않게 프롬프트로 막고(temperature 0.3), 스트림에서는 지금 쓰고 있는 단어 하나만 붙잡아 둡니다. 다 쓴 단어에 출처나 질문에 없는 가나·한자가 있으면 짧은 LLM 호출로 그 단어만 고치고, 실패하면 그 글자를 지웁니다. 답변 하나당 교정 호출은 최대 3번입니다.
- **원문 옮기기 방지:** 프롬프트에서 직접 인용을 15단어 안팎으로 제한하고, 발췌는 구간당 900자까지만 넘깁니다. 스트림에서는 답변을 단어 단위로 출처 자막과 맞춰 보고(글자·숫자만 비교, 20자 조각), 연속 일치가 약 80자(공백·문장부호 포함 약 100자)를 넘으면 그 뒤로 이어지는 일치 단어는 내보내지 않고 "…" 하나로 바꿉니다. 이런 답변은 저장·캐시하지 않습니다.
- **이력:** `history`는 이전 답변의 `answer_id`로 받고, 서버가 저장해 둔 질문과 답변을 문맥으로 씁니다. v1 형식(`q`, `a`)도 받지만 그때는 클라이언트가 보낸 글이 섞이므로 답변을 저장·캐시하지 않습니다.
- **캐시와 공유:** 이력 없는 같은 질문·필터는 `ANSWER_CACHE_TTL`초 동안 메모리에서 바로 줍니다. 끝까지 만든 답변(출처가 있고, 이력이 `answer_id` 형식이거나 없고, 원문을 길게 옮기지 않은 것)은 `STATE_DIR/answers.sqlite`에 30일 동안 두고 `/api/answers/{id}`로 돌려줍니다. 요청자 IP는 저장하지 않습니다. `STATE_DIR`이 비어 있거나 쓸 수 없으면 공유를 끕니다(`/api/meta`의 `features.share`).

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

- 요청 수 제한은 IP별로 질문 분당 10회, 검색(장면 찾기 포함) 분당 60회, 그 밖의 GET은 엔드포인트 묶음(meta, videos, answers)마다 분당 60회, 자동완성은 분당 120회입니다(`RATE_*`). 넘으면 `429`와 `Retry-After`(다음 요청까지 남은 초)를 줍니다. `/api/health`는 제한하지 않습니다. 질문은 전체 합계도 분당 `RATE_ASK_GLOBAL_PER_MIN`(기본 120)회로 묶습니다. IPv6는 /64 단위로 셉니다. 제한기는 최대 `RATE_MAX_KEYS`개 항목만 기억합니다.
- 재작성·답변·후속 질문 호출은 모두 `LLM_CONCURRENCY`개 자리를 나눠 씁니다. 재작성과 후속 질문은 자리가 안 나면 건너뜁니다. 단어 교정 호출은 답변이 자리를 잡고 있는 동안에만, 답변당 최대 3번 합니다.
- `TRUST_CF_CONNECTING_IP=true`이면(기본 꺼짐) `TRUSTED_PROXIES`(기본 `private`: 루프백·사설망)에서 온 요청에 한해 `CF-Connecting-IP` 헤더를 클라이언트 IP로 씁니다. Cloudflare 터널을 거친 요청만 들어오는 경우에만 켭니다.
- LLM 동시 호출은 `LLM_CONCURRENCY`(기본 3)개로 묶고, 자리가 `LLM_QUEUE_TIMEOUT`초 안에 나지 않으면 SSE `error`를 보냅니다.
- POST 본문은 `MAX_BODY_BYTES`(기본 16 KB) 이하여야 하고 `Content-Length`가 있어야 합니다(없으면 411, 넘으면 413).
- 전사본은 저작물이므로 어떤 엔드포인트도 원문 전체를 주지 않습니다. 발췌는 약 300자 스니펫뿐이고, `/api/videos/*`는 제목·채널·날짜·길이와 장면 스니펫만 줍니다.
- 오류 메시지에는 내부 정보를 넣지 않습니다. 자세한 내용은 서버 로그에만 남깁니다. 접근 로그와 질문 내용은 남기지 않습니다.
- 전사본 원문과 인덱스(`data/`, `index/`, `models/`)는 서버에만 둡니다.
