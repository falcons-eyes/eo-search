# 검색 API 계약

프런트엔드(`web/`)와 검색 서버(`server/`)가 함께 지키는 규격이다. API 주소는 레포에 적지 않는다.
프런트엔드는 빌드할 때 GitHub Actions 변수 `EO_API_BASE`로 받는다.

## 공통

- 모든 응답은 JSON이다. `/api/ask`만 `text/event-stream`(SSE)으로 응답한다.
- CORS: 서버 환경변수 `ALLOWED_ORIGINS`에 적은 출처만 허용한다(예: Pages 출처, 로컬 개발 출처).
- 요청 수 제한을 넘으면 `429`와 `{"error": "rate_limited"}`를 돌려준다.

## 출처(Source) 객체

```json
{
  "n": 1,
  "video_id": "YhdAEReWHk0",
  "channel": "EO Korea",
  "title": "…",
  "upload_date": "2017-09-14",
  "start": 123.4,
  "end": 183.0,
  "url": "https://www.youtube.com/watch?v=YhdAEReWHk0&t=123s",
  "snippet": "발췌문. 최대 약 300자"
}
```

- `channel`은 `"EO Korea"` 또는 `"EO"`(영어 채널)이다.
- `start`와 `end`는 초 단위다. `url`의 `t`는 `start`를 내림한 값이다.

## GET /api/health

```json
{"ok": true, "videos": 1284, "chunks": 21000}
```

## GET /api/search?q=...&k=10&channel=all|ko|en

LLM 없이 검색 결과만 돌려준다.

```json
{"q": "...", "results": [Source, ...]}
```

## POST /api/ask

요청 본문:

```json
{"q": "질문", "k": 8, "channel": "all"}
```

- `q`는 1~500자다.
- `k`의 기본값은 8이고 최대 12다.

SSE 이벤트는 다음 순서로 온다.

1. `event: sources` / `data: {"sources": [Source, ...]}`
2. `event: token` / `data: {"t": "텍스트 조각"}`, 여러 번 온다.
3. `event: done` / `data: {}`

중간에 오류가 나면 `event: error` / `data: {"message": "..."}`가 온다.

답변은 질문과 같은 언어로 쓴다. 근거는 `[1]`, `[2]`처럼 출처의 `n`을 인용한다.
