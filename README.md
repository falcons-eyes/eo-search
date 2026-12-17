# eo-search

EO 스타트업 인터뷰 영상을 자연어로 검색하는 서비스입니다. EO Korea와 EO(영어) 채널 영상이 대상입니다.
질문하면 LLM이 영상 내용을 근거로 답변하고, 근거가 된 영상 구간을 해당 시점부터 바로 재생해 줍니다.

```
브라우저 (GitHub Pages, web/)
   │  HTTPS, CORS 허용 목록, 요청 수 제한
   ▼
검색 API (server/)  ──  하이브리드 검색: SQLite FTS5 + 다국어 임베딩, RRF로 결합
   │
   ▼
LLM (OpenAI 호환 엔드포인트)
```

## 구성

| 경로 | 내용 |
|---|---|
| `web/` | 정적 프런트엔드. GitHub Pages로 배포합니다. |
| `server/` | 인덱싱 스크립트와 검색·답변 API(FastAPI, SSE). |
| `docs/API.md` | 프런트엔드와 서버가 함께 지키는 API 규격. |
| `scripts/check-leaks.sh` | 커밋 전에 비밀값과 내부 주소가 들어가지 않았는지 검사합니다. |

## 레포에 두지 않는 것

이 레포는 공개 레포입니다. 다음은 절대 커밋하지 않습니다.

- **비밀값:** API 키, 토큰.
- **내부 주소:** 사설·Tailscale IP, `*.ts.net`, NAS 경로, 내부 호스트명. 이런 값은 모두 서버의 `.env`에 두고 코드는 환경변수로만 읽습니다. `.env`는 `.gitignore`로 제외되어 있습니다.
- **API 공개 주소:** 레포가 아니라 GitHub Actions 저장소 변수 `EO_API_BASE`에 둡니다. Pages를 배포할 때 `web/config.js`가 만들어집니다.
- **전사본 원문과 인덱스:** EO 저작물이므로 검색 서버에만 둡니다. 사이트에는 짧은 발췌와 유튜브 구간 링크만 나옵니다.

### 검사 장치

- **pre-commit 훅:** `git config core.hooksPath .githooks`로 켭니다. `.gitleaks.toml`의 기본 규칙에 사설 IP, Tailscale, NAS 경로, 내부 호스트명 규칙을 더해 검사합니다.
- **CI:** 모든 push와 PR마다 `leak-scan` 워크플로가 전체 이력을 검사합니다.

## 로컬 개발

```bash
git config core.hooksPath .githooks
python3 -m http.server -d web 8000   # 목(mock) 모드: http://localhost:8000/?mock=1
```

서버를 띄우는 방법은 `server/README.md`에 있습니다.

## 주의

- 전사본은 음성 인식(ASR) 결과를 교정한 것이라 오류가 남아 있을 수 있습니다.
- 영상의 저작권은 EO에 있습니다. 이 서비스는 검색과 원본 영상 링크만 제공합니다.
