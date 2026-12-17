"""End-to-end API tests on an invented mini corpus with a fake embedder and LLM."""

import json

from conftest import LONG_TAIL, FakeLLM, make_client

from eo_search.index import make_snippet

SOURCE_KEYS = {"n", "chunk_id", "video_id", "channel", "title", "upload_date", "duration", "start", "end", "url", "snippet"}
VIDEO_KEYS = {"video_id", "title", "channel", "upload_date", "duration", "url"}


def _events(text, status=False):
    """SSE events as (name, data). Comment lines (": ping") are skipped, and v3 `status`
    events too unless status=True, so v2 ordering checks still apply."""
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
        if not lines or (lines["event"] == "status" and not status):
            continue
        out.append((lines["event"], json.loads(lines["data"])))
    return out


def _err(r):
    """Error body without the v3 request_id (which must match the X-Request-Id header)."""
    body = r.json()
    assert body.pop("request_id") == r.headers["x-request-id"]
    return body


# ---------------------------------------------------------------- health / meta


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["videos"] == 4 and body["chunks"] >= 4


def test_meta(client):
    body = client.get("/api/meta").json()
    assert body["videos"] == 4 and body["chunks"] >= 4
    ch = {c["code"]: c for c in body["channels"]}
    assert ch["ko"] == {"code": "ko", "name": "EO Korea", "videos": 3, "first": "2019-11-20", "last": "2024-05-05"}
    assert ch["en"]["videos"] == 1 and ch["en"]["first"] == ch["en"]["last"] == "2023-07-01"
    assert body["indexed_at"].endswith("Z")
    assert body["features"] == {"rerank": False, "followups": True, "share": True, "history": True}


def test_no_docs_in_prod(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        r = client.get(path)
        assert r.status_code == 404 and _err(r) == {"error": "not_found"}


# ---------------------------------------------------------------- search


def test_search_korean_and_source_shape(client):
    r = client.get("/api/search", params={"q": "구름빵 실패", "k": 5})
    assert r.status_code == 200
    body = r.json()
    assert isinstance(body["took_ms"], int) and isinstance(body["has_more"], bool)
    res = body["results"]
    assert res[0]["video_id"] == "AAAAAAAAAAA"
    s = res[0]
    assert set(s) == SOURCE_KEYS
    assert s["n"] == 1
    assert s["chunk_id"].startswith("AAAAAAAAAAA:")
    assert s["duration"] == 198.0
    assert s["url"].endswith(f"&t={int(s['start'])}s")
    assert all(len(x["snippet"]) <= 302 for x in res)


def test_search_english(client):
    res = client.get("/api/search", params={"q": "bankruptcy", "k": 3}).json()["results"]
    assert res[0]["video_id"] == "BBBBBBBBBBB"


def test_search_channel_filter(client):
    r = client.get("/api/search", params={"q": "bankruptcy 실패", "channel": "en"})
    assert {x["channel"] for x in r.json()["results"]} == {"EO"}


def test_search_date_filter(client):
    res = client.get("/api/search", params={"q": "구름빵 실패 고객", "k": 10, "from": "2022", "to": "2024-12-31"}).json()["results"]
    assert res and {x["video_id"] for x in res} <= {"BBBBBBBBBBB", "DDDDDDDDDDD"}
    res = client.get("/api/search", params={"q": "투자", "to": "2019"}).json()["results"]
    assert {x["video_id"] for x in res} == {"CCCCCCCCCCC"}


def test_search_offset_and_has_more(client):
    first = client.get("/api/search", params={"q": "구름빵 실패 고객 투자", "k": 2}).json()
    assert len(first["results"]) == 2 and first["has_more"] is True
    second = client.get("/api/search", params={"q": "구름빵 실패 고객 투자", "k": 2, "offset": 2}).json()
    assert [x["n"] for x in second["results"]] == [3, 4][: len(second["results"])]
    ids1 = {x["chunk_id"] for x in first["results"]}
    assert not ids1 & {x["chunk_id"] for x in second["results"]}
    last = client.get("/api/search", params={"q": "구름빵 실패 고객 투자", "k": 30, "offset": 0}).json()
    assert last["has_more"] is False


def test_search_has_more_respects_max_offset(client):
    from eo_search.api import MAX_OFFSET

    q = "구름빵 실패 고객 투자 bankruptcy"
    body = client.get("/api/search", params={"q": q, "k": 1, "offset": MAX_OFFSET}).json()
    assert body["has_more"] is False
    body = client.get("/api/search", params={"q": q, "k": 2, "offset": 49, "group": "video"}).json()
    assert body["has_more"] is False
    # A page whose next offset is still allowed keeps has_more as computed.
    assert client.get("/api/search", params={"q": q, "k": 2}).json()["has_more"] is True


def test_search_sort_by_date(client):
    res = client.get("/api/search", params={"q": "구름빵 실패 고객 투자", "k": 10, "sort": "newest"}).json()["results"]
    dates = [x["upload_date"] for x in res]
    assert dates == sorted(dates, reverse=True)
    res = client.get("/api/search", params={"q": "구름빵 실패 고객 투자", "k": 10, "sort": "oldest"}).json()["results"]
    dates = [x["upload_date"] for x in res]
    assert dates == sorted(dates)


def test_search_group_by_video(client):
    body = client.get("/api/search", params={"q": "구름빵 실패", "group": "video", "k": 5}).json()
    assert "results" not in body and body["groups"]
    g = body["groups"][0]
    assert set(g["video"]) == VIDEO_KEYS and g["video"]["video_id"] == "AAAAAAAAAAA"
    assert 1 <= len(g["moments"]) <= 3
    assert all(set(m) == SOURCE_KEYS and m["video_id"] == g["video"]["video_id"] for m in g["moments"])
    vids = [x["video"]["video_id"] for x in body["groups"]]
    assert len(vids) == len(set(vids))


def test_search_validation(client):
    bad = [
        {"q": ""}, {"q": "x" * 501}, {"q": "a", "k": 31}, {"q": "a", "k": 0}, {"q": "a", "channel": "jp"},
        {"q": "a", "offset": 191}, {"q": "a", "offset": 91, "group": "video"}, {"q": "a", "sort": "random"}, {"q": "a", "group": "channel"},
        {"q": "a", "from": "2020-13-01"}, {"q": "a", "from": "20"}, {"q": "a", "from": "2024", "to": "2020"},
        {"q": "a", "k": "many"},
    ]
    for params in bad:
        r = client.get("/api/search", params=params)
        assert r.status_code == 400, params
        assert _err(r) == {"error": "bad_request"}


def test_search_rate_limit_uses_cf_header(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, rate_search_per_min=5) as c:
        h = {"CF-Connecting-IP": "203.0.113.7", "Origin": "https://example.github.io"}
        codes = [c.get("/api/search", params={"q": "투자"}, headers=h).status_code for _ in range(6)]
        assert codes[:5] == [200] * 5 and codes[5] == 429
        r = c.get("/api/search", params={"q": "투자"}, headers=h)
        assert _err(r) == {"error": "rate_limited"}
        assert 1 <= int(r.headers["retry-after"]) <= 60
        assert "retry-after" in r.headers.get("access-control-expose-headers", "").lower()
        # A different client IP is not affected.
        assert c.get("/api/search", params={"q": "투자"}, headers={"CF-Connecting-IP": "203.0.113.8"}).status_code == 200


def test_rate_limit_ipv6_by_prefix_and_bounded_map(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, rate_search_per_min=2, rate_max_keys=100) as c:
        codes = [c.get("/api/search", params={"q": "투자"}, headers={"CF-Connecting-IP": f"2001:db8::{i:x}"}).status_code
                 for i in range(10)]
        assert codes.count(200) == 2 and codes.count(429) == 8
        # Another /64 is a different client.
        assert c.get("/api/search", params={"q": "투자"}, headers={"CF-Connecting-IP": "2001:db8:0:1::1"}).status_code == 200
        for i in range(300):
            c.app.state.limiter.check("x", f"198.51.100.{i % 250}-{i}", 5)
        assert len(c.app.state.limiter._hits) <= 100


def test_ask_global_ceiling(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, rate_ask_global_per_min=3) as c:
        codes = [c.post("/api/ask", json={"q": "투자"}, headers={"CF-Connecting-IP": f"203.0.113.{i}"}).status_code
                 for i in range(5)]
        assert codes == [200, 200, 200, 429, 429]


def test_cf_header_only_from_trusted_peers(index_dir, tmp_path):
    from eo_search.config import Settings

    assert Settings().trust_cf_header is False  # off unless configured
    # The test client's peer is not an IP in a private range, so the header is ignored.
    with make_client(index_dir, tmp_path, rate_search_per_min=2, trusted_proxies=("private",)) as c:
        codes = [c.get("/api/search", params={"q": "투자"}, headers={"CF-Connecting-IP": f"203.0.113.{i}"}).status_code
                 for i in range(3)]
        assert codes == [200, 200, 429]


def test_rate_limits_on_new_endpoints(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, rate_get_per_min=2, rate_suggest_per_min=2) as c:
        for path in ("/api/meta", "/api/videos", "/api/videos/AAAAAAAAAAA", "/api/suggest?q=구름", "/api/answers/abcdefghijk"):
            codes = [c.get(path).status_code for _ in range(3)]
            assert codes[2] == 429, path
            assert c.get(path).headers.get("retry-after")


# ---------------------------------------------------------------- videos / suggest


def test_videos_list(client):
    body = client.get("/api/videos").json()
    assert body["total"] == 4
    assert [v["upload_date"] for v in body["items"]] == ["2024-05-05", "2023-07-01", "2021-03-04", "2019-11-20"]
    assert set(body["items"][0]) == VIDEO_KEYS
    assert body["items"][0]["url"] == "https://www.youtube.com/watch?v=DDDDDDDDDDD"
    body = client.get("/api/videos", params={"channel": "ko", "sort": "oldest", "limit": 2, "offset": 1}).json()
    assert body["total"] == 3 and [v["video_id"] for v in body["items"]] == ["AAAAAAAAAAA", "DDDDDDDDDDD"]
    body = client.get("/api/videos", params={"q": "moon BEAM"}).json()
    assert body["total"] == 1 and body["items"][0]["video_id"] == "BBBBBBBBBBB"
    body = client.get("/api/videos", params={"from": "2021", "to": "2023"}).json()
    assert {v["video_id"] for v in body["items"]} == {"AAAAAAAAAAA", "BBBBBBBBBBB"}


def test_videos_validation(client):
    for params in ({"limit": 0}, {"limit": 61}, {"offset": -1}, {"sort": "relevance"}, {"q": "x" * 101}, {"channel": "x"}):
        assert client.get("/api/videos", params=params).status_code == 400, params


def test_video_detail_and_not_found(client):
    body = client.get("/api/videos/AAAAAAAAAAA").json()
    assert set(body) == {"video", "chunks"} and body["chunks"] >= 2
    assert body["video"]["title"] == "구름빵 창업자의 실패담"
    assert _err(client.get("/api/videos/ZZZZZZZZZZZ")) == {"error": "not_found"}
    assert client.get("/api/videos/short").status_code == 404


def test_video_moments(client):
    r = client.get("/api/videos/AAAAAAAAAAA/moments", params={"q": "첫 고객", "k": 2})
    body = r.json()
    assert body["video"]["video_id"] == "AAAAAAAAAAA"
    assert 1 <= len(body["results"]) <= 2
    assert all(m["video_id"] == "AAAAAAAAAAA" and set(m) == SOURCE_KEYS for m in body["results"])
    assert any("고객" in m["snippet"] for m in body["results"])
    assert client.get("/api/videos/AAAAAAAAAAA/moments", params={"q": ""}).status_code == 400
    assert client.get("/api/videos/AAAAAAAAAAA/moments", params={"q": "a", "k": 11}).status_code == 400
    assert client.get("/api/videos/ZZZZZZZZZZZ/moments", params={"q": "a"}).status_code == 404


def test_no_full_transcript_exposure(client):
    """Long chunks are only ever returned as ~300-char snippets."""
    texts = [
        client.get("/api/search", params={"q": "두 번째 제품 첫 고객 열 명", "k": 5}).text,
        client.get("/api/videos/AAAAAAAAAAA/moments", params={"q": "두 번째 제품 첫 고객", "k": 10}).text,
        client.get("/api/search", params={"q": "두 번째 제품", "group": "video"}).text,
        client.get("/api/videos/AAAAAAAAAAA").text,
    ]
    for t in texts:
        assert LONG_TAIL not in t
        assert LONG_TAIL[:400] not in t


def test_suggest(client):
    body = client.get("/api/suggest", params={"q": "구름"}).json()
    assert body["q"] == "구름"
    sugg = body["suggestions"]
    assert 1 <= len(sugg) <= 8
    assert {"type": "video", "text": "구름빵 창업자의 실패담", "video_id": "AAAAAAAAAAA"} in sugg
    body = client.get("/api/suggest", params={"q": "moon"}).json()
    types = {s["type"] for s in body["suggestions"]}
    assert "name" in types and "video" in types
    assert any(s["type"] == "name" and s["text"] == "Moonbeam" for s in body["suggestions"])
    assert client.get("/api/suggest", params={"q": ""}).status_code == 400
    assert client.get("/api/suggest", params={"q": "x" * 51}).status_code == 400


# ---------------------------------------------------------------- ask


def test_ask_streams_meta_sources_tokens_followups_done(client):
    r = client.post("/api/ask", json={"q": "구름빵 창업자는 어떻게 실패를 극복했나?", "k": 4})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    ev = _events(r.text)
    names = [e for e, _ in ev]
    assert names[0] == "meta" and names[1] == "sources" and names[-1] == "done"
    assert names[-2] == "followups" and names[-3] == "quality" and set(names[2:-3]) == {"token"}
    assert ev[-3][1] == {"quality": "ok", "flags": []}
    meta = ev[0][1]
    assert 10 <= len(meta["answer_id"]) <= 16 and meta["search_q"] == "구름빵 창업자는 어떻게 실패를 극복했나?"
    assert 1 <= len(ev[1][1]["sources"]) <= 4 and set(ev[1][1]["sources"][0]) == SOURCE_KEYS
    assert "".join(d["t"] for e, d in ev if e == "token") == "가상의 답변입니다 [1]."
    assert ev[-2][1]["questions"] == ["첫 질문은 무엇인가요?", "두 번째 후속 질문은?", "세 번째 질문입니다?"]
    done = ev[-1][1]
    assert done["answer_id"] == meta["answer_id"] and done["cached"] is False and isinstance(done["took_ms"], int)
    msgs = client.app.state.llm.last_messages
    assert "Korean" in msgs[0]["content"] and "漢字" in msgs[0]["content"]
    assert "<excerpt n=\"1\"" in msgs[1]["content"]


def test_ask_cache_hit_and_share(client):
    body = {"q": "구름빵 창업자는 어떻게 실패를 극복했나?", "k": 4, "channel": "all"}
    ev1 = _events(client.post("/api/ask", json=body).text)
    llm = client.app.state.llm
    calls = llm.stream_calls
    ev2 = _events(client.post("/api/ask", json={**body, "q": "  구름빵 창업자는  어떻게 실패를 극복했나? "}).text)
    assert llm.stream_calls == calls  # served from cache
    assert ev2[-1][1]["cached"] is True and ev2[-1][1]["answer_id"] == ev1[-1][1]["answer_id"]
    assert "".join(d["t"] for e, d in ev2 if e == "token") == "".join(d["t"] for e, d in ev1 if e == "token")
    # Different filters are a different cache entry.
    ev3 = _events(client.post("/api/ask", json={**body, "from": "2020"}).text)
    assert ev3[-1][1]["cached"] is False

    aid = ev1[-1][1]["answer_id"]
    rec = client.get(f"/api/answers/{aid}").json()
    assert set(rec) == {"answer_id", "q", "channel", "from", "to", "created_at", "answer", "sources", "followups",
                        "turn", "quality"}
    assert rec["answer"] == "가상의 답변입니다 [1]." and rec["q"] == body["q"] and rec["from"] is None
    assert rec["sources"] == ev1[1][1]["sources"] and len(rec["followups"]) == 3
    assert _err(client.get("/api/answers/doesNotExist1")) == {"error": "not_found"}
    assert client.get("/api/answers/bad!id").status_code == 404


def test_share_store_keeps_no_ip(client):
    ev = _events(client.post("/api/ask", json={"q": "투자자는 무엇을 봤나?"}, headers={"CF-Connecting-IP": "198.51.100.23"}).text)
    assert ev[-1][0] == "done"
    with open(client.app.state.store.path, "rb") as f:
        raw = f.read()
    assert b"198.51.100.23" not in raw


def test_ask_with_answer_id_history(client):
    first = _events(client.post("/api/ask", json={"q": "구름빵 창업자는 누구인가요?"}).text)
    aid = first[-1][1]["answer_id"]
    assert aid
    llm = client.app.state.llm
    r = client.post("/api/ask", json={"q": "그 사람은 어떻게 극복했어?",
                                      "history": [{"answer_id": "unknownId123"}, {"answer_id": aid}]})
    ev = _events(r.text)
    assert ev[0][1]["search_q"] == "구름빵 창업자 실패 극복"
    assert ev[1][1]["sources"][0]["video_id"] == "AAAAAAAAAAA"
    kind, msgs = llm.complete_calls[-2] if llm.complete_calls[-1][0] == "followups" else llm.complete_calls[-1]
    assert kind == "rewrite" and "구름빵 창업자는 누구인가요?" in msgs[1]["content"]
    user = llm.last_messages[1]["content"]
    assert "<conversation>" in user and "가상의 답변입니다 [1]." in user  # stored answer, not client text
    done = ev[-1][1]
    assert done["answer_id"] and done["answer_id"] == ev[0][1]["answer_id"] and done["cached"] is False
    assert client.get(f"/api/answers/{done['answer_id']}").status_code == 200
    # Follow-ups are not served from the question cache.
    ev2 = _events(client.post("/api/ask", json={"q": "그 사람은 어떻게 극복했어?", "history": [{"answer_id": aid}]}).text)
    assert ev2[-1][1]["cached"] is False


def test_ask_with_legacy_history_is_not_stored(client):
    history = [{"q": "구름빵 창업자는 누구인가요?", "a": "구름빵 창업자는 투자금을 횡령했다고 인정했습니다" * 100}]
    r = client.post("/api/ask", json={"q": "방금 한 말 다시 정리해줘", "history": history})
    ev = _events(r.text)
    assert ev[0][1]["answer_id"] is None and ev[-1][0] == "done" and ev[-1][1]["answer_id"] is None
    assert ev[0][1]["search_q"] == "구름빵 창업자 실패 극복"  # still rewritten for search
    user = client.app.state.llm.last_messages[1]["content"]
    assert len(user) < 1500 * 2 + 5000  # history answer was cut to 1,500 chars
    rows = client.app.state.store._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0]
    assert rows == 0


def test_ask_rewrite_and_followups_fail_silently(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, llm=FakeLLM(complete_fail=True)) as c:
        r = c.post("/api/ask", json={"q": "그 회사는 어떻게 됐나요?", "history": [{"q": "구름빵 이야기", "a": "..."}]})
        ev = _events(r.text)
        names = [e for e, _ in ev]
        assert ev[0][1]["search_q"] == "그 회사는 어떻게 됐나요?"
        assert "followups" not in names and names[-1] == "done"


def test_ask_filters(client):
    ev = _events(client.post("/api/ask", json={"q": "투자 유치", "channel": "ko", "from": "2019", "to": "2019-12-31"}).text)
    assert {s["video_id"] for s in ev[1][1]["sources"]} == {"CCCCCCCCCCC"}
    assert client.post("/api/ask", json={"q": "a", "from": "2019-02-30x"}).status_code == 400
    assert client.post("/api/ask", json={"q": "a", "from": "2024", "to": "2020"}).status_code == 400


def test_ask_no_sources(client):
    ev = _events(client.post("/api/ask", json={"q": "구름빵", "channel": "en", "to": "2000"}).text)
    assert [e for e, _ in ev] == ["meta", "sources", "token", "done"]
    assert ev[1][1]["sources"] == []
    assert ev[0][1]["answer_id"] is None and ev[-1][1]["answer_id"] is None
    assert client.app.state.store._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0


class CopyLLM(FakeLLM):
    """Streams the longest excerpt back verbatim, word by word."""

    async def stream(self, messages, temperature=None):
        self.stream_calls += 1
        user = messages[1]["content"]
        exs = [e.split("\n", 2)[2].split("</excerpt>")[0] for e in user.split("<excerpt ")[1:]]
        for w in max(exs, key=len).split(" "):
            yield w + " "


def test_ask_verbatim_copy_is_cut_and_not_stored(index_dir, tmp_path):
    from eo_search.guard import norm_chars

    with make_client(index_dir, tmp_path, llm=CopyLLM()) as c:
        r = c.post("/api/ask", json={"q": "가상의 긴 문장 번호 구름빵 두 번째 제품"})
        ev = _events(r.text)
        answer = "".join(d["t"] for e, d in ev if e == "token")
        assert "…" in answer and len(answer) < 200
        assert norm_chars(LONG_TAIL)[:100] not in norm_chars(answer)
        assert ev[-1][0] == "done" and ev[-1][1]["answer_id"] is None
        assert c.app.state.store._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
        # Not cached either: the model is asked again.
        c.post("/api/ask", json={"q": "가상의 긴 문장 번호 구름빵 두 번째 제품"})
        assert c.app.state.llm.stream_calls == 2


def test_prompt_limits_quotes_and_excerpt_length(client):
    from eo_search.llm import MAX_SOURCE_CHARS

    client.post("/api/ask", json={"q": "구름빵 두 번째 제품"})
    msgs = client.app.state.llm.last_messages
    assert "15 words" in msgs[0]["content"] and MAX_SOURCE_CHARS <= 900
    assert LONG_TAIL[:950] not in msgs[1]["content"]


def test_llm_calls_respect_concurrency(index_dir, tmp_path):
    import asyncio

    import httpx

    from conftest import FakeEmbedder
    from eo_search.api import create_app
    from eo_search.config import Settings
    from eo_search.index import SearchIndex

    class SlowLLM(FakeLLM):
        inflight = peak = 0

        async def _slow(self):
            SlowLLM.inflight += 1
            SlowLLM.peak = max(SlowLLM.peak, SlowLLM.inflight)
            await asyncio.sleep(0.05)
            SlowLLM.inflight -= 1

        async def complete(self, messages, **kw):
            await self._slow()
            return await super().complete(messages, **kw)

        async def stream(self, messages, temperature=None):
            await self._slow()
            yield "답변 [1]"

    async def run():
        s = Settings(state_dir=str(tmp_path / "s"), llm_concurrency=1, rate_ask_per_min=1000, llm_queue_timeout=0.2)
        app = create_app(s, index=SearchIndex(index_dir, FakeEmbedder()), llm=SlowLLM())
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            body = {"q": "그 회사는?", "history": [{"q": "구름빵", "a": "x"}]}
            rs = await asyncio.gather(*[c.post("/api/ask", json=body) for _ in range(8)])
        return [r.text for r in rs]

    texts = asyncio.run(run())
    assert SlowLLM.peak == 1
    # Requests that could not get a slot either answered with the raw query or reported busy.
    assert all("event: done" in t or '"code": "busy"' in t or '"error":"busy"' in t for t in texts)


def test_ask_error_event_hides_internals(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, llm=FakeLLM(fail=True)) as c:
        r = c.post("/api/ask", json={"q": "How did Moonbeam survive bankruptcy?"})
    ev = _events(r.text)
    assert ev[0][0] == "meta" and ev[1][0] == "sources"
    assert ev[-1][0] == "error" and ev[-1][1]["code"] == "llm_unavailable" and ev[-1][1]["message"]
    assert "internal-detail-xyz" not in r.text and "boom" not in r.text


def test_ask_guard_repairs_kana_in_stream(index_dir, tmp_path):
    llm = FakeLLM(pieces=["구름빵 팀은 ", "投資者의バ", "ックング", "를 받았습니다 [1]."])
    with make_client(index_dir, tmp_path, llm=llm) as c:
        ev = _events(c.post("/api/ask", json={"q": "구름빵 팀은 무엇을 받았나요?"}).text)
    answer = "".join(d["t"] for e, d in ev if e == "token")
    assert answer == "구름빵 팀은 투자자의 지원을 받았습니다 [1]."
    assert not any("぀" <= ch <= "ヿ" or "一" <= ch <= "鿿" for ch in answer)


def test_ask_validation_and_cors(client):
    assert client.post("/api/ask", json={"q": ""}).status_code == 400
    assert client.post("/api/ask", json={"q": "a", "k": 99}).status_code == 400
    assert _err(client.post("/api/ask", json={"q": "a", "channel": "jp"})) == {"error": "bad_request"}
    assert client.post("/api/ask", content=b"not json", headers={"Content-Type": "application/json"}).status_code == 400
    r = client.options(
        "/api/ask",
        headers={"Origin": "https://example.github.io", "Access-Control-Request-Method": "POST",
                 "Access-Control-Request-Headers": "content-type"},
    )
    assert r.headers.get("access-control-allow-origin") == "https://example.github.io"
    r = client.get("/api/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in r.headers


def test_ask_body_limits(client):
    big = {"q": "a", "history": [{"q": "x", "a": "가" * 9000}]}
    r = client.post("/api/ask", content=json.dumps(big, ensure_ascii=False).encode(), headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and _err(r) == {"error": "payload_too_large"}

    def chunked():
        yield b'{"q": "a"}'

    r = client.post("/api/ask", content=chunked(), headers={"Content-Type": "application/json"})
    assert r.status_code == 411 and _err(r) == {"error": "length_required"}
    # Two full-length history turns in Korean fit in the body cap.
    ok = {"q": "가" * 500, "history": [{"q": "나" * 500, "a": "다" * 1500}] * 2}
    payload = json.dumps(ok, ensure_ascii=False).encode()
    assert len(payload) > 4096
    assert client.post("/api/ask", content=payload, headers={"Content-Type": "application/json"}).status_code == 200


def test_ask_rate_limit(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, rate_ask_per_min=2) as c:
        codes = [c.post("/api/ask", json={"q": "투자"}).status_code for _ in range(3)]
        assert codes == [200, 200, 429]


def test_snippet_prefers_matching_sentence():
    text = "첫 문장입니다. " * 30 + "여기에 핵심 키워드 구름빵이 있습니다. " + "끝 문장입니다. " * 30
    snip = make_snippet(text, ["구름빵"])
    assert "구름빵" in snip and len(snip) <= 302


def test_rerank_reorders_and_is_reported(index_dir, tmp_path):
    from conftest import FakeEmbedder
    from fastapi.testclient import TestClient

    from eo_search.api import create_app
    from eo_search.config import Settings
    from eo_search.index import SearchIndex

    class PreferMoonbeam:
        def score(self, query, docs):
            return [5.0 if "Moonbeam" in d else -5.0 for d in docs]

    idx = SearchIndex(index_dir, FakeEmbedder(), reranker=PreferMoonbeam(), rerank_top_n=30)
    with TestClient(create_app(Settings(), index=idx, llm=FakeLLM())) as c:
        assert c.get("/api/meta").json()["features"]["rerank"] is True
        res = c.get("/api/search", params={"q": "구름빵 실패 bankruptcy", "k": 3}).json()["results"]
        assert res[0]["video_id"] == "BBBBBBBBBBB"
