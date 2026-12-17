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

---

# v3 추가 사항

v3도 **추가만** 한다. v2 클라이언트는 그대로 동작해야 한다.

## 공통 (v3)

- 새 오류 코드: `busy`(503, LLM 대기열이 가득 참. `Retry-After` 헤더 포함), `unavailable`(503, 색인 준비 전).
- 모든 응답에 `X-Request-Id` 헤더를 붙인다(CORS로 노출). 오류 응답 본문에도 `"request_id"`를 넣는다.

## 페이지네이션 (v3)

목록형 응답은 같은 모양의 페이지 정보를 준다.

```json
{"total": 137, "total_capped": false, "offset": 20, "next_offset": 40, "has_more": true}
```

- `next_offset`은 다음 페이지의 `offset`이다. 마지막 페이지면 `null`이고 `has_more`는 `false`다.
- `total_capped`가 `true`이면 `total`은 후보 상한에서 잘린 값이다("200개 이상").

### GET /api/search (v3)

- 후보 상한을 200으로 늘린다. `offset`은 0~190, `k`는 1~30이다. 날짜순 정렬도 관련도 상위 200개 안에서 한다.
- `group=video`이면 `offset`은 0~90이고, `total`은 후보 안의 서로 다른 영상 수다.
- 응답에 위 페이지 정보(`total`, `total_capped`, `offset`, `next_offset`)를 더한다. `has_more`는 그대로 둔다.

### GET /api/videos (v3)

- `limit`은 1~60이다. 응답에 `offset`, `next_offset`, `has_more`를 더한다(`total`은 v2부터 있다).

## 대화 스레드 (v3)

후속 질문으로 이어진 답변은 서버에서 하나의 대화로 묶는다.

- `history`의 마지막 `answer_id`가 새 답변의 부모(`parent_id`)가 된다. 서버가 저장한 답변만 부모가 될 수 있다.
- 프롬프트 문맥으로는 지금처럼 최근 2턴만 쓴다. `history`는 최대 2개 그대로다.
- **소유자 키:** `POST /api/ask`는 선택 필드 `"owner_key"`를 받는다. 브라우저가 한 번 만들어 두고 모든 질문에 보내는
  무작위 문자열이다(URL에 쓸 수 있는 문자 `A-Z a-z 0-9 - _`, 22~64자, 형식이 틀리면 `400`). 서버는 키의 SHA-256(서버 비밀값을
  섞을 수 있다)만 답변과 함께 저장하고, 키 자체는 저장하거나 기록하거나 돌려주지 않는다. 키 없이 한 질문은 소유자가 없다.
- 캐시된 답변을 다른 소유자가 받으면 그 소유자의 새 `answer_id`(같은 내용, `turn` 1)를 준다. 남의 답변 ID로 스레드를 만들 수 없게 하려는 것이다.

### GET /api/answers/{answer_id} (v3)

응답에 `"turn": 1`(대화 안에서 몇 번째 질문인지, 1부터)과 `"quality": "ok" | "partial" | "unverified" | null`을 더한다.
`quality`는 답변을 만들 때 보낸 `event: quality` 값이다. 이 필드가 생기기 전에 저장된 답변은 `null`이다.
`parent_id`는 주지 않는다. 답변 하나의 링크로는 그 답변만 보이고, 앞선 질문은 사용자가 대화 전체를 공유해 스레드 공유 ID를 만들었을 때만 보인다(아래).

### POST /api/threads (v3)

대화 전체를 공유할 때 부른다. 그 답변에서 끝나는 대화에 무작위 공유 ID를 발급한다.

```json
요청: {"answer_id": "<저장된 답변 ID>", "owner_key": "<그 답변을 물을 때 보낸 키>"}
응답: {"thread_id": "<공유 ID, 답변 ID와 같은 문자 12~16자>", "turns": 3}
```

- 같은 `answer_id`로 다시 부르면 같은 `thread_id`를 준다.
- 저장되지 않았거나 만료된 답변, `owner_key`가 없거나 그 답변의 소유자 키가 아니면(소유자 없는 답변 포함) 모두 같은 `404 not_found`다. 본문이 JSON이 아니거나 `answer_id`가 문자열이 아니면 `400 bad_request`.
- 본문은 1 KB 이하(넘으면 `413 payload_too_large`)이고 `Content-Length`가 있어야 한다. `/api/answers`와 같은 요청 수 제한 묶음을 쓴다.
- 공유 ID는 답변과 같이 30일(`SHARE_DAYS`) 뒤 지운다.

### GET /api/threads/{thread_id} (v3)

`POST /api/threads`로 받은 공유 ID만 받는다. 답변 ID를 넣으면 `404 not_found`다(답변 하나의 링크로 앞선 대화를 볼 수 없다).
공유 ID가 가리키는 답변에서 부모를 따라 올라가 대화를 돌려준다. 오래된 턴부터, 최대 10턴이다.
마지막 답변과 소유자가 같은 턴까지만 올라간다. 소유자가 다르거나 없는 턴, 만료된 턴을 만나면 거기서 끊고 `truncated: true`를 준다.
이 판단은 공유 ID를 만들 때가 아니라 읽을 때마다 한다.

```json
{"thread_id": "<공유 ID>", "truncated": false,
 "turns": [AnswerRecord, ...]}
```

`AnswerRecord`는 `GET /api/answers/{id}` 응답과 같은 모양이다(`parent_id` 없음, 순서가 곧 연결이다). 없으면 `404 not_found`.

## POST /api/ask (v3)

새 SSE 이벤트와 필드(클라이언트는 모르는 것을 무시한다):

- `event: status` / `data: {"stage": "rewriting" | "searching" | "generating"}`: 진행 단계. 0번 이상 온다.
- 주석 줄 `: ping`을 약 10초마다 보낸다(연결 유지). SSE 규격상 클라이언트는 무시한다.
- `done`에 `"parent_id": "…" | null`을 더한다.
- `event: error`의 `code`에 `busy`가 더해진다. 이때 `data`에 `"retry_after": 초`가 있다.
  출처(`sources`)를 이미 보낸 뒤 LLM이 실패하면 `error`가 오고, 클라이언트는 받은 출처를 그대로 보여 준다.
- 클라이언트가 연결을 끊으면 서버는 LLM 생성을 멈춘다.
- 한 클라이언트가 동시에 진행할 수 있는 답변은 2개(`ASK_MAX_INFLIGHT_PER_CLIENT`)다. 넘으면 스트림을 열기 전에
  `429 rate_limited`와 짧은 `Retry-After`를 준다. 검색(`/api/search`, `/api/videos/{id}/moments`)도 같은 방식으로 4개까지다.
- `event: quality` / `data: {"quality": "ok" | "partial" | "no_evidence" | "unverified", "flags": [...]}`:
  답변 검증 결과. `followups` 앞에 0~1번 온다. `no_evidence`면 저장하지 않고(`answer_id`는 `null`) 후속 질문도 없다.
  `unverified`는 인용이 없거나 대부분 빠졌거나 원문을 길게 옮겼거나 언어가 맞지 않는 답이다. 화면에는 보여 주되 "출처를 확인해 주세요"
  같은 안내를 붙일 수 있다. 클라이언트는 모르는 플래그를 무시한다.

## GET /api/ready (v3)

준비 상태 점검용이다. 루프백(컨테이너 헬스체크)은 제한하지 않고, 그 밖의 요청은 분당 30회(`RATE_READY_PER_MIN`)로 제한한다.
색인·저장소 점검 결과는 2초 동안 재사용한다. 내부 주소나 모델 이름은 넣지 않는다.

```json
{"ok": true, "index": true, "store": true, "llm": "ok"}
```

`llm`은 `ok` | `down`이다(`down`은 LLM이 설정되지 않았거나 회로 차단기가 열린 상태). 대기열이 붐비는지는 드러내지 않는다.
색인이나 저장소가 준비되지 않았으면 `503`과 `"ok": false`를 준다.
`llm`이 `down`이어도 검색은 되므로 `ok`는 `true`일 수 있다.

## 서버 구현 메모 (v3)

규격 범위 안에서 서버가 정한 세부 사항이다. 클라이언트는 이 내용에 기대지 않아도 된다.

- `status` 순서: `rewriting`(이력이 있을 때, 그리고 영어 질문의 교차 언어 검색어 확장을 할 때)과 `searching`은 `meta`보다 먼저 온다. `generating`은 `sources` 뒤, LLM 자리를 얻은 다음에 온다. 캐시 응답에는 `status`가 없다.
- SSE `error`의 `data`에는 `request_id`가 있다. 회로 차단기가 열려 LLM을 부르지 않은 경우 `llm_unavailable`에도 `retry_after`가 붙는다.
- `busy`(503)는 검색 대기열이 가득 찬 경우에도 `/api/search`, `/api/videos/{id}/moments`에서 올 수 있다.
- `/api/ready`에는 `"search": "ok" | "degraded"`가 더 있다. `degraded`는 의미 검색이 실패해 어휘 검색만 쓰는 상태다.
- 스레드: 10턴보다 길 때도 최근 10턴만 주고 `truncated: true`다. `thread_id`는 언제나 요청한 공유 ID다. `/api/threads`(GET·POST)는 `/api/answers`와 같은 요청 수 제한 묶음을 쓴다.
- `group=video`의 `total_capped`는 후보 200개 밖에 후보가 더 있을 때 `true`다. `/api/videos`의 `total_capped`는 늘 `false`다.
- `done.parent_id`는 답변이 저장된 경우(`answer_id`가 `null`이 아님)에만 값이 있다.
- 색인이 아직 올라오지 않았으면 검색·답변·영상 API는 `503 unavailable`과 `Retry-After`를 준다.
- 캐시에서 다시 보낸 답변의 `answer_id`는 처음 저장에 성공했을 때만 값이 있다. 검색 일부가 실패했거나(`search: degraded`)
  필요한 검색어 확장을 하지 못한 답변은 캐시하지 않는다.
