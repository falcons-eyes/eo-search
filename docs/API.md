# 검색 API 계약 (v2)

프런트엔드(`web/`)와 검색 서버(`server/`)가 함께 지키는 규격이다. API 주소는 레포에 적지 않는다.
프런트엔드는 빌드할 때 GitHub Actions 변수 `EO_API_BASE`로 받는다.

v1의 요청과 응답은 그대로 유효하다. v2는 필드와 엔드포인트를 **추가**만 한다.
클라이언트는 모르는 필드와 모르는 SSE 이벤트를 무시해야 한다.

## 공통

- 모든 응답은 JSON이다. `/api/ask`만 `text/event-stream`(SSE)으로 응답한다.
- 오류 응답은 `{"error": "<code>"}` 형식이다. v1의 `invalid_request`, `internal_error`는 v2에서 각각 `bad_request`, `internal`로 바뀌었다. 코드는 `bad_request`, `not_found`, `rate_limited`,
  `payload_too_large`, `length_required`, `llm_unavailable`, `internal`이다.
- CORS: 서버 환경변수 `ALLOWED_ORIGINS`에 적은 출처만 허용한다.
- 요청 수 제한(IP당 분당): `POST /api/ask` 10회, `/api/suggest` 120회, 그 밖의 GET은 묶음별로 60회다
  (검색과 장면 찾기, meta, 영상 목록, 공유 답변). `/api/health`는 제한하지 않는다.
  넘으면 `429`와 실제 대기 초를 담은 `Retry-After` 헤더를 돌려준다. CORS로 이 헤더를 노출한다.
- 공통 필터 파라미터. 검색, 질문, 영상 목록에서 같은 뜻으로 쓴다.
  - `channel`: `all`(기본) | `ko`(EO Korea) | `en`(EO, 영어 채널)
  - `from`, `to`: 게시일 범위. `YYYY` 또는 `YYYY-MM-DD` 형식이고, 양 끝을 포함한다. 생략하면 제한이 없다.

## 출처(Source) 객체

```json
{
  "n": 1,
  "chunk_id": "YhdAEReWHk0:12",
  "video_id": "YhdAEReWHk0",
  "channel": "EO Korea",
  "title": "…",
  "upload_date": "2017-09-14",
  "duration": 1834.0,
  "start": 123.4,
  "end": 183.0,
  "url": "https://www.youtube.com/watch?v=YhdAEReWHk0&t=123s",
  "snippet": "발췌문. 최대 약 300자"
}
```

- `channel`은 `"EO Korea"` 또는 `"EO"`(영어 채널)이다.
- `start`, `end`, `duration`은 초 단위다. `url`의 `t`는 `start`를 내림한 값이다.
- `chunk_id`는 v2에서 추가했다. 인덱스를 다시 만들기 전까지 바뀌지 않는다.
- `duration`은 v2에서 추가했다. 알 수 없으면 `null`이다.
- 썸네일은 서버가 주지 않는다. 클라이언트가 `https://i.ytimg.com/vi/{video_id}/mqdefault.jpg`로 만든다.

## 영상(Video) 객체

```json
{"video_id": "…", "title": "…", "channel": "EO Korea", "upload_date": "2024-07-24",
 "duration": 1834.0, "url": "https://www.youtube.com/watch?v=…"}
```

## GET /api/health

```json
{"ok": true, "videos": 1284, "chunks": 16206}
```

## GET /api/meta (v2)

화면에 보여 줄 색인 정보와 서버 기능을 알려 준다.

```json
{
  "videos": 1284, "chunks": 16206,
  "channels": [
    {"code": "ko", "name": "EO Korea", "videos": 993, "first": "2017-09-14", "last": "2026-12-14"},
    {"code": "en", "name": "EO", "videos": 291, "first": "2022-09-01", "last": "2026-12-11"}
  ],
  "indexed_at": "2026-12-17T02:00:00Z",
  "features": {"rerank": true, "followups": true, "share": true, "history": true}
}
```

## GET /api/search

LLM 없이 검색 결과만 돌려준다.

파라미터:

- `q`: 1~500자
- `k`: 1~30, 기본값 10
- `offset`: 0~50, 기본값 0. 더 보기에 쓴다.
- `channel`, `from`, `to`: 공통 필터
- `sort`: `relevance`(기본) | `newest` | `oldest`. 날짜순은 관련도 상위 후보 안에서 정렬한다.
- `group`: `none`(기본) | `video`

```json
{"q": "...", "took_ms": 84, "has_more": true, "results": [Source, ...]}
```

- `n`은 `offset` + 순번이다.
- 날짜순 정렬은 관련도 상위 60개 안에서만 한다. `offset + k`가 60을 넘으면 `has_more`는 `false`다.

`group=video`이면 `results` 대신 `groups`를 준다. 이때 `k`와 `offset`은 영상 수를 센다.
각 영상의 장면은 최대 3개이고, 장면의 `n`은 응답 전체에서 1부터 이어진다.

```json
{"q": "...", "took_ms": 90, "has_more": false,
 "groups": [{"video": Video, "moments": [Source, ...]}]}
```

## POST /api/ask

요청 본문은 16 KB 이하이며 `Content-Length`가 있어야 한다.

```json
{
  "q": "질문",
  "k": 8,
  "channel": "all",
  "from": "2020",
  "to": "2026",
  "history": [{"answer_id": "k3J9xQ2a1b"}]
}
```

- `q`는 1~500자다.
- `k`의 기본값은 8이고 최대 12다.
- `history`(v2)는 후속 질문용이다. 이전 턴의 `answer_id`를 오래된 것부터 최대 2개 보낸다.
  서버는 저장해 둔 질문과 답변만 문맥으로 쓰고, 클라이언트가 보낸 답변 본문은 받지 않는다.
  `history`가 있으면 서버가 질문을 독립된 검색어로 바꿔 검색한다. 모르거나 만료된 `answer_id`는 건너뛴다.
- v1 방식인 `{"q": "...", "a": "..."}` 형식의 이력도 받는다. 이 경우 답변을 저장하지 않으므로
  `meta`와 `done`의 `answer_id`는 `null`이다(공유 링크 없음).

SSE 이벤트는 다음 순서로 온다. 클라이언트는 모르는 이벤트를 무시한다.

1. `event: meta` / `data: {"answer_id": "k3J9xQ2a1b", "search_q": "실제로 검색한 문장"}` (v2)
2. `event: sources` / `data: {"sources": [Source, ...]}`
3. `event: token` / `data: {"t": "텍스트 조각"}`, 여러 번 온다.
4. `event: followups` / `data: {"questions": ["후속 질문", "…", "…"]}` (v2, 0~3개. 실패하면 오지 않는다.)
5. `event: done` / `data: {"answer_id": "k3J9xQ2a1b", "cached": false, "took_ms": 2310}`

중간에 오류가 나면 `event: error` / `data: {"code": "llm_unavailable", "message": "..."}`가 온다.

- 답변은 질문과 같은 언어로 쓴다. 한국어 답변에는 일본어 가나나 한자가 섞이면 안 된다.
  고유명사와 인용한 영어 표현만 예외다.
- 근거는 `[1]`, `[2]`처럼 출처의 `n`을 인용한다.
- 근거를 찾지 못한 답변은 저장하지 않는다. `answer_id`는 `null`이고 `followups`는 오지 않는다.
- 답변이 출처 자막을 길게 그대로 옮긴 경우(약 100자 이상 연속 일치)에도 저장하지 않고 `answer_id`는 `null`이다.
  클라이언트는 `answer_id`가 `null`이면 공유 버튼을 숨긴다.
- 같은 질문과 필터, 이력 없음의 조합은 서버가 15분 동안 캐시하고, 캐시 응답은 원래의 `answer_id`를 준다. 캐시에서 주면 `done.cached`가 `true`이고,
  토큰을 한꺼번에 몇 번에 나눠 보낸다.

## GET /api/answers/{answer_id} (v2)

공유 링크용이다. 끝까지 생성된 답변만 저장하고 30일 뒤 지운다. 요청자 IP는 저장하지 않는다.

```json
{"answer_id": "k3J9xQ2a1b", "q": "…", "channel": "all", "from": null, "to": null,
 "created_at": "2026-12-17T03:00:00Z", "answer": "…", "sources": [Source, ...], "followups": ["…"]}
```

없거나 만료되었으면 `404 {"error": "not_found"}`를 돌려준다. `answer_id`는 영문자, 숫자, `_`, `-`로 된 10~16자다.

## GET /api/videos (v2)

영상 목록이다. 제목, 채널, 날짜만 돌려주며 자막은 주지 않는다.

파라미터:

- `channel`, `from`, `to`: 공통 필터
- `q`: 제목 검색, 0~100자
- `sort`: `newest`(기본) | `oldest`
- `limit`: 1~50, 기본값 24
- `offset`: 0 이상

```json
{"total": 993, "items": [Video, ...]}
```

## GET /api/videos/{video_id} (v2)

```json
{"video": Video, "chunks": 14}
```

## GET /api/videos/{video_id}/moments?q=...&k=5 (v2)

한 영상 안에서 질문과 가까운 장면을 찾는다. `q`는 1~500자, `k`는 1~10이다.

```json
{"video": Video, "results": [Source, ...]}
```

## GET /api/suggest?q=... (v2)

검색창 자동완성이다. `q`는 1~50자이고, 영상 제목과 그 안의 인물·회사 이름에서 최대 8개를 찾는다.

```json
{"q": "토스", "suggestions": [
  {"type": "name", "text": "토스", "videos": 3},
  {"type": "video", "text": "…제목…", "video_id": "…"}
]}
```

`type`은 `name`(인물·회사 이름, 최대 3개이며 `videos`는 그 이름이 나온 영상 수) 또는 `video`다.
