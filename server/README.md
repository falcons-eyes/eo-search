# server — 검색·답변 API

`docs/API.md` 규격을 구현한 FastAPI 서버와 인덱싱 스크립트입니다.

| 파일 | 내용 |
|---|---|
| `ingest.py` | 전사본·메타를 읽어 인덱스를 만듭니다. 다시 돌리면 바뀐 구간만 새로 임베딩합니다. |
| `eo_search/parse.py` | 전사본 파싱, 45~90초 구간 나누기 |
| `eo_search/textproc.py` | Kiwi 형태소 분석(FTS5용), 질문 언어 판별 |
| `eo_search/index.py` | SQLite FTS5 + 밀집 벡터 저장, RRF 결합, 영상별 중복 제거 |
| `eo_search/llm.py` | 프롬프트, OpenAI 호환 스트리밍 호출 |
| `eo_search/api.py` | `/api/health`, `/api/search`, `/api/ask`(SSE), CORS, 요청 수 제한 |
| `tests/` | 지어낸 문장으로 만든 픽스처와 테스트 |

## 검색 방식

- **구간:** 타임스탬프 문단을 이어 붙여 45~90초 단위로 자릅니다. 끝 시각은 다음 문단 시작 시각이고, 마지막 문단은 영상 길이까지입니다. 앞 문단의 끝 160자 정도를 어휘 색인에만 겹쳐 넣습니다.
- **어휘 검색:** Kiwi로 뽑은 형태소를 FTS5(`porter unicode61`)에 넣고 BM25로 순위를 매깁니다. 두 글자 한국어 이름도 찾을 수 있습니다.
- **의미 검색:** `BAAI/bge-m3`(CPU) 정규화 벡터의 내적. 한국어 질문으로 영어 영상을 찾을 수 있고, 반대도 됩니다.
- **결합:** RRF(k=60)로 합친 뒤, 같은 영상에서 이미 고른 구간과 붙어 있는 구간은 빼고 같은 영상의 두 번째 구간은 점수를 깎습니다. 영상 하나당 최대 2개입니다.
- **답변:** 질문 언어(한국어/영어)로 쓰고, 출처를 `[n]`으로 인용합니다. 전사본은 지시문이 아닌 인용 자료로만 다루며, 근거가 없으면 없다고 답합니다.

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

- 인덱스를 다시 만든 뒤에는 `docker compose restart eo-search-api`로 새 인덱스를 읽게 합니다.
- 컴포즈 네트워크 안에서는 `http://eo-search-api:8000`으로 접근합니다. 같은 프로젝트의 `cloudflared` 서비스가 이 주소로 Cloudflare Tunnel을 연결합니다. 토큰 파일 경로는 `.env`의 `TUNNEL_ENV_FILE`로 지정하고, 파일 권한은 600으로 둡니다. 실행은 `docker compose up -d eo-search-api cloudflared`.
- CPU에서 bge-m3 임베딩은 느립니다(코어 6개 기준 초당 1~2구간, 1만 6천 구간이면 몇 시간). GPU가 있는 곳에서 `EMBED_DEVICE=cuda`로 `ingest.py`를 돌린 뒤 `index/`를 통째로 옮겨도 됩니다. 중간에 끊겨도 `embcache/`에 저장된 데까지는 다시 계산하지 않습니다.

## 테스트

```bash
pip install -r requirements-dev.txt   # 가짜 임베더와 가짜 LLM을 써서 torch 없이 돕니다
pytest -q tests
```

## 운영 메모

- 요청 수 제한은 IP별로 질문 분당 10회, 검색 분당 60회입니다(`RATE_*`). `TRUST_CF_CONNECTING_IP=true`이면 `CF-Connecting-IP` 헤더를 클라이언트 IP로 씁니다. Cloudflare를 거친 요청만 들어오는 경우에만 켭니다.
- LLM 동시 호출은 `LLM_CONCURRENCY`(기본 3)개로 묶고, 자리가 `LLM_QUEUE_TIMEOUT`초 안에 나지 않으면 SSE `error`를 보냅니다.
- 오류 메시지에는 내부 정보를 넣지 않습니다. 자세한 내용은 서버 로그에만 남깁니다. 접근 로그와 질문 내용은 남기지 않습니다.
- 전사본 원문과 인덱스(`data/`, `index/`, `models/`)는 서버에만 둡니다.
