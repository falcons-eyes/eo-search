"""Regression tests for the v3 code review (H1, M1, M2, L1-L10) and security audit
(M1, L1-L4, I1) findings. Each test names the finding it pins down."""

import asyncio
import dataclasses
import json
import logging
import sqlite3
import threading
import time

import httpx
import pytest
from conftest import FakeEmbedder, FakeLLM, make_client

from eo_search.api import SSEResponse, create_app
from eo_search.config import Settings
from eo_search.embed import QueryBatcher
from eo_search.index import CONN_IDLE, Filters, SearchIndex
from eo_search.llm import LLMClient, LLMError, LLMUpstreamError
from eo_search.resilience import SlotGate
from eo_search.store import AnswerStore, migrate


def _events(text):
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(ln.split(": ", 1) for ln in block.splitlines() if not ln.startswith(":"))
        if lines and lines.get("event") != "status":
            out.append((lines["event"], json.loads(lines["data"])))
    return out


class SlowLLM(FakeLLM):
    def __init__(self, delay=0.3, n=3, **kw):
        super().__init__(**kw)
        self.delay, self.n = delay, n

    async def stream(self, messages, temperature=None):
        self.stream_calls += 1
        for i in range(self.n):
            await asyncio.sleep(self.delay)
            yield f"조각{i} "


def _app(index_dir, tmp_path, llm=None, verifiers=None, **kw):
    base = dict(state_dir=str(tmp_path / "s"), rate_ask_per_min=1000, rate_ask_global_per_min=1000,
                llm_expected_answer_seconds=0)
    base.update(kw)
    return create_app(Settings(**base), index=SearchIndex(index_dir, FakeEmbedder()), llm=llm or FakeLLM(),
                      verifiers=verifiers)


class BadReranker:
    def score(self, q, docs):
        raise RuntimeError("boom")


# ---------------------------------------------------------------- H1: connection pool


def test_h1_short_lived_threads_do_not_leak_connections(index_dir):
    idx = SearchIndex(index_dir, None)
    results = []
    for _ in range(50):
        t = threading.Thread(target=lambda: results.append(idx.lexical("구름빵", Filters(), 10)))
        t.start()
        t.join()
    assert all(results) and len(results) == 50
    assert idx.open_connections <= 1  # sequential use reuses one pooled connection

    # Concurrent use opens more, but only CONN_IDLE stay open afterwards.
    barrier = threading.Barrier(CONN_IDLE + 8)

    def worker():
        with idx._conn() as con:
            barrier.wait(timeout=5)
            con.execute("SELECT 1").fetchall()

    ts = [threading.Thread(target=worker) for _ in range(CONN_IDLE + 8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert idx.open_connections == CONN_IDLE
    idx.close()
    assert idx.open_connections == 0


def test_h1_database_errors_are_logged_and_mark_the_search_degraded(index_dir, caplog):
    idx = SearchIndex(index_dir, FakeEmbedder())
    idx._connect = lambda: sqlite3.connect(":memory:")  # no chunks_fts table: a real failure
    with caplog.at_level(logging.WARNING, logger="eo_search.index"):
        ranked, degraded = idx.ranked_info("구름빵 실패", Filters(), 100)
    assert degraded and ranked  # dense still answers
    assert any("full-text search failed" in r.getMessage() for r in caplog.records)
    assert len(idx._pcache) == 0 and len(idx._rcache) == 0


def test_h1_fts_syntax_errors_stay_quiet(index_dir, caplog):
    idx = SearchIndex(index_dir, None)
    with caplog.at_level(logging.WARNING, logger="eo_search.index"):
        ids, ok = idx._lexical('"unterminated', Filters(), 10)
    assert ok and not any("full-text" in r.getMessage() for r in caplog.records)


def test_l10_closed_index_returns_empty_instead_of_raising(index_dir):
    idx = SearchIndex(index_dir, None)
    assert idx.lexical("구름빵", Filters(), 5)
    idx.close()
    assert idx.lexical("구름빵", Filters(), 5) == []  # ProgrammingError at shutdown is handled
    assert idx.ping() is False


# ---------------------------------------------------------------- M1: aux holders


def test_m1_aux_holders_are_not_counted_twice():
    async def main():
        g = SlotGate(capacity=4, max_queue=12, max_wait=60, initial_hold=8.0)
        tickets = [g.reserve() for _ in range(8)]
        hold = asyncio.Event()

        async def aux():
            async with g.try_slot(5):
                await hold.wait()

        tasks = [asyncio.create_task(aux()) for _ in range(8)]
        await asyncio.sleep(0.05)
        snap = (g.in_use, g.waiting, g.aux_in_use, g.aux_waiting, g.position(), g.admit_saturated())
        hold.set()
        await asyncio.gather(*tasks)
        for t in tickets:
            t.release()
        return snap, g

    (in_use, waiting, aux_in, aux_wait, pos, sat), g = asyncio.run(main())
    assert (in_use, waiting, aux_in, aux_wait) == (4, 4, 4, 4)
    assert pos == 8 + 1 - 4 and sat is False  # 8 admitted asks, not 16
    assert g.aux_in_use == g.aux_waiting == g.in_use == g.reserved == 0


def test_l10_cancelled_hold_is_not_sampled():
    async def main():
        g = SlotGate(capacity=1, max_queue=1, max_wait=10, initial_hold=8.0)

        async def hold():
            async with g.slot():
                await asyncio.sleep(10)

        t = asyncio.create_task(hold())
        await asyncio.sleep(0.02)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        async with g.slot():
            pass
        return g

    g = asyncio.run(main())
    assert g._samples == 2 and g.in_use == 0  # the seed plus the completed hold only


# ---------------------------------------------------------------- M2 / L6: degraded results are not cached


def test_m2_rerank_failure_is_not_cached(index_dir):
    idx = SearchIndex(index_dir, FakeEmbedder(), reranker=BadReranker())
    pool, degraded = idx.pool_info("구름빵", Filters())
    assert pool and degraded
    assert len(idx._pcache) == 0 and len(idx._rcache) == 0
    idx.reranker = None
    idx.clear_caches()
    pool, degraded = idx.pool_info("구름빵", Filters())
    assert not degraded and len(idx._pcache) == 1


def test_m2_degraded_flag_is_per_call_not_shared(index_dir):
    """A healthy call that finishes while another call's dense leg fails still caches
    (and the failing call does not), whatever the shared dense_ok says."""
    idx = SearchIndex(index_dir, FakeEmbedder())
    orig = idx.dense

    def flaky(q, f, depth):
        if "실패" in q:
            raise RuntimeError("model down")
        return orig(q, f, depth)

    idx.dense = flaky
    _, bad = idx.pool_info("구름빵 실패", Filters())
    _, good = idx.pool_info("구름빵", Filters())
    assert bad and not good
    assert len(idx._pcache) == 1


def test_l6_degraded_search_answer_is_not_cached(index_dir, tmp_path):
    llm = FakeLLM()
    with make_client(index_dir, tmp_path, llm=llm) as c:
        idx = c.app.state.index

        def broken(*a, **k):
            raise RuntimeError("model down")

        idx.dense = broken
        for _ in range(2):
            ev = _events(c.post("/api/ask", json={"q": "구름빵 창업자는?"}).text)
            assert ev[-1][0] == "done" and ev[-1][1]["cached"] is False
        assert llm.stream_calls == 2


def test_l6_answer_without_wanted_expansion_is_not_cached(index_dir, tmp_path):
    en = ["The founder said the first product failed ", "and the team started again [1]."]
    llm = FakeLLM(complete_fail=True, pieces=en)  # expansion fails (so do follow-ups)
    with make_client(index_dir, tmp_path, llm=llm) as c:
        for _ in range(2):
            ev = _events(c.post("/api/ask", json={"q": "Tell me about Gureumppang"}).text)
            assert ev[-1][1]["cached"] is False
        assert llm.stream_calls == 2
    llm = FakeLLM(pieces=en)
    with make_client(index_dir, tmp_path / "b", llm=llm) as c:
        for _ in range(2):
            c.post("/api/ask", json={"q": "Tell me about Gureumppang"})
        assert llm.stream_calls == 1  # expansion ran: cached as usual


# ---------------------------------------------------------------- L5: cache replays only stored ids


def test_l5_failed_store_write_replays_null_answer_id(index_dir, tmp_path):
    with make_client(index_dir, tmp_path) as c:
        def fail(rec):
            raise sqlite3.OperationalError("disk I/O error")

        c.app.state.store.put = fail
        ev1 = _events(c.post("/api/ask", json={"q": "구름빵 창업자는?"}).text)
        assert ev1[-1][1]["answer_id"] is None
        ev2 = _events(c.post("/api/ask", json={"q": "구름빵 창업자는?"}).text)
        assert ev2[-1][1]["cached"] is True
        assert ev2[0] == ("meta", {"answer_id": None, "search_q": "구름빵 창업자는?"})
        assert ev2[-1][1]["answer_id"] is None


# ---------------------------------------------------------------- L1, L2, L3: LLM client


def _llm(handler, **kw):
    s = dataclasses.replace(Settings(), llm_base_url="http://llm.test/v1", llm_model="m", llm_retries=0, **kw)
    return LLMClient(s, transport=httpx.MockTransport(handler))


async def _drain(c):
    out = []
    async for p in c.stream([{"role": "user", "content": "q"}]):
        out.append(p)
    return out


def test_l1_waiting_for_headers_counts_against_first_token_timeout():
    async def handler(request):
        await asyncio.sleep(2.0)
        return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n')

    c = _llm(handler, llm_first_token_timeout=0.3, llm_read_timeout=0.3, llm_total_timeout=5.0)

    async def run():
        t0 = time.monotonic()
        with pytest.raises(LLMUpstreamError, match="first token timeout"):
            await _drain(c)
        return time.monotonic() - t0

    assert asyncio.run(run()) < 1.0
    assert c.breaker.failures == 1


def test_l1_total_timeout_bounds_the_header_wait_too():
    async def handler(request):
        await asyncio.sleep(2.0)
        return httpx.Response(200, content=b"data: [DONE]\n\n")

    c = _llm(handler, llm_first_token_timeout=5.0, llm_total_timeout=0.3)

    async def run():
        t0 = time.monotonic()
        with pytest.raises(LLMError, match="total timeout"):
            await _drain(c)
        return time.monotonic() - t0

    assert asyncio.run(run()) < 1.0
    assert c.breaker.failures == 0  # the total budget is request-specific


@pytest.mark.parametrize("body", [b"data: 1\n\n", b'data: ["x"]\n\n', b'data: {"choices": [1]}\n\n',
                                  b'data: {"choices": [{"delta": "x"}]}\n\n', b'data: {"choices": 5}\n\n'])
def test_l2_malformed_chunks_are_upstream_failures(body):
    c = _llm(lambda request: httpx.Response(200, content=body + b"data: [DONE]\n\n"))
    with pytest.raises(LLMUpstreamError, match="malformed stream"):
        asyncio.run(_drain(c))
    assert c.breaker.failures == 1


@pytest.mark.parametrize("status,counts", [(400, False), (404, False), (413, False), (422, False),
                                           (401, True), (403, True), (429, True), (500, True), (503, True)])
def test_l3_only_upstream_health_failures_count(status, counts):
    c = _llm(lambda request: httpx.Response(status, content=b"{}"))
    with pytest.raises(LLMError):
        asyncio.run(_drain(c))
    assert c.breaker.failures == (1 if counts else 0)


def test_l3_client_cannot_open_the_breaker_with_bad_requests():
    c = _llm(lambda request: httpx.Response(400, content=b'{"error":"context length exceeded"}'),
             llm_breaker_failures=2)
    for _ in range(5):
        with pytest.raises(LLMError):
            asyncio.run(_drain(c))
    assert c.breaker.state == "closed" and c.available()


def test_l3_local_pool_timeout_and_error_events_do_not_count():
    def pool_full(request):
        raise httpx.PoolTimeout("pool")

    c = _llm(pool_full)
    with pytest.raises(LLMError, match="pool"):
        asyncio.run(_drain(c))
    assert c.breaker.failures == 0
    c = _llm(lambda request: httpx.Response(200, content=b'data: {"error": {"message": "x"}}\n\n'))
    with pytest.raises(LLMError, match="error event"):
        asyncio.run(_drain(c))
    assert c.breaker.failures == 0


def test_l3_failed_request_specific_probe_is_released_not_reopened():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(503 if calls["n"] <= 2 else 400, content=b"{}")

    c = _llm(handler, llm_breaker_failures=2, llm_breaker_reset=0.05)
    for _ in range(2):
        with pytest.raises(LLMError):
            asyncio.run(_drain(c))
    assert c.breaker.state == "open"
    time.sleep(0.06)
    with pytest.raises(LLMError):
        asyncio.run(_drain(c))  # the probe gets a 400: no verdict
    assert c.breaker.state == "half_open" and c.breaker.allow() is not None


def test_l3_complete_timeout_and_malformed_response():
    async def slow(request):
        await asyncio.sleep(1.0)
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    c = _llm(slow)
    with pytest.raises(LLMError, match="timeout"):
        asyncio.run(c.complete([{"role": "user", "content": "q"}], timeout=0.1))
    assert c.breaker.failures == 0  # our own short budget
    c = _llm(lambda request: httpx.Response(200, json=[1, 2]))
    with pytest.raises(LLMUpstreamError):
        asyncio.run(c.complete([{"role": "user", "content": "q"}]))
    assert c.breaker.failures == 1


# ---------------------------------------------------------------- L4: start send failure


def test_l4_failed_start_send_still_runs_on_close():
    closed = []
    started = []

    async def gen():
        started.append(1)
        yield b"event: x\ndata: {}\n\n"

    resp = SSEResponse(gen(), on_close=lambda: closed.append(1))

    async def receive():
        await asyncio.sleep(10)

    async def send(msg):
        raise OSError("socket gone")

    asyncio.run(resp({"type": "http"}, receive, send))
    assert closed == [1] and started == []


def test_l4_ask_reservation_freed_when_first_send_fails(index_dir, tmp_path):
    app = _app(index_dir, tmp_path)

    async def run():
        body = json.dumps({"q": "구름빵 실패"}).encode()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": "/api/ask", "raw_path": b"/api/ask", "query_string": b"",
                 "root_path": "", "headers": [(b"content-type", b"application/json"),
                                              (b"content-length", str(len(body)).encode())],
                 "client": ("127.0.0.1", 1), "server": ("t", 80)}
        sent = {"body": False}

        async def receive():
            if not sent["body"]:
                sent["body"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            await asyncio.sleep(10)

        async def send(msg):
            if msg["type"] == "http.response.start" and "text/event-stream" in dict(msg["headers"]).get(
                    b"content-type", b"").decode():
                raise OSError("socket gone")

        await app(scope, receive, send)

    asyncio.run(run())
    g = app.state.llm_gate
    assert g.reserved == 0 and g.in_use == 0
    assert app.state.ask_inflight.count("127.0.0.1") == 0


# ---------------------------------------------------------------- L7: query batcher


def test_l7_short_encoder_output_fails_every_caller_without_spinning():
    qb = QueryBatcher(lambda texts: [[0.0]] * (len(texts) - 1), max_batch=8)
    errors = []

    def call(i):
        try:
            qb.encode_one(f"q{i}")
        except RuntimeError as e:
            errors.append(str(e))

    ts = [threading.Thread(target=call, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=5)
    assert not any(t.is_alive() for t in ts)
    assert len(errors) == 6 and all("vectors" in e for e in errors)


def test_l7_base_exception_settles_futures_and_propagates():
    class Stop(BaseException):
        pass

    def enc(texts):
        raise Stop()

    qb = QueryBatcher(enc, max_batch=4)
    with pytest.raises(Stop):
        qb.encode_one("a")
    assert qb._pending == []


# ---------------------------------------------------------------- L9: index not ready


def test_l9_requests_before_the_index_is_ready_get_503_unavailable():
    from fastapi.testclient import TestClient

    app = create_app(Settings(state_dir=""), index=None, llm=FakeLLM())
    c = TestClient(app, raise_server_exceptions=False)  # no lifespan: the index never loads
    for r in (c.get("/api/search", params={"q": "구름빵"}), c.get("/api/meta"),
              c.post("/api/ask", json={"q": "구름빵"}), c.get("/api/videos")):
        assert r.status_code == 503 and r.json()["error"] == "unavailable"
        assert r.headers["retry-after"]


# ---------------------------------------------------------------- L10: migration rollback


def test_l10_migrate_keeps_the_original_error_if_rollback_fails(tmp_path):
    real = sqlite3.connect(tmp_path / "a.sqlite", isolation_level=None)

    class Con:
        def executescript(self, sql):
            return real.executescript(sql)

        def execute(self, sql, *a):
            if sql.startswith("ALTER"):
                raise sqlite3.OperationalError("disk full")
            if sql == "ROLLBACK":
                raise sqlite3.OperationalError("cannot rollback - no transaction is active")
            return real.execute(sql, *a)

    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        migrate(Con())


# ---------------------------------------------------------------- security M1: fair share


def test_sec_m1_per_client_inflight_cap_for_asks(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, SlowLLM(delay=0.15, n=2), ask_max_inflight_per_client=2,
                   trust_cf_header=True, trusted_proxies=("*",))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            mine = [c.post("/api/ask", json={"q": f"구름빵 실패 {i}"}, headers={"cf-connecting-ip": "203.0.113.5"})
                    for i in range(3)]
            other = c.post("/api/ask", json={"q": "구름빵 다른 사람"}, headers={"cf-connecting-ip": "203.0.113.9"})
            rs = await asyncio.gather(*mine, other)
        return rs, app

    rs, app = asyncio.run(run())
    codes = sorted(r.status_code for r in rs[:3])
    assert codes == [200, 200, 429]
    over = next(r for r in rs[:3] if r.status_code == 429)
    assert over.json()["error"] == "rate_limited" and int(over.headers["retry-after"]) <= 5
    assert rs[3].status_code == 200  # another client is not affected
    assert app.state.ask_inflight.count("203.0.113.5") == 0 and app.state.llm_gate.reserved == 0


def test_sec_m1_busy_refusals_do_not_drain_the_global_budget(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, SlowLLM(delay=0.2, n=2), llm_concurrency=1, llm_max_queue=0,
                   rate_ask_global_per_min=3, ask_max_inflight_per_client=0)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            first = asyncio.create_task(c.post("/api/ask", json={"q": "구름빵 실패"}))
            for _ in range(100):
                await asyncio.sleep(0.01)
                if app.state.llm_gate.in_use or app.state.llm_gate.reserved:
                    break
            refused = [await c.post("/api/ask", json={"q": f"구름빵 {i}"}) for i in range(10)]
            await first
            later = await c.post("/api/ask", json={"q": "구름빵 나중"})
        return refused, later

    refused, later = asyncio.run(run())
    assert {r.status_code for r in refused} == {503}
    assert later.status_code == 200  # 10 busy refusals used none of the 3 global tokens


def test_sec_m1_per_client_inflight_cap_for_searches(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, search_max_inflight_per_client=1)
        idx = app.state.index
        orig = idx.page

        def slow_page(*a, **k):
            time.sleep(0.2)
            return orig(*a, **k)

        idx.page = slow_page
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            rs = await asyncio.gather(*[c.get("/api/search", params={"q": "구름빵"}) for _ in range(2)])
        return rs, app

    rs, app = asyncio.run(run())
    assert sorted(r.status_code for r in rs) == [200, 429]
    assert app.state.search_inflight.count("127.0.0.1") == 0


# ---------------------------------------------------------------- security L4: quality is stored


def test_sec_l4_quality_is_stored_and_returned(index_dir, tmp_path):
    def partial(draft):
        draft.events.append(("quality", {"quality": "partial", "flags": ["x"]}))

    from fastapi.testclient import TestClient

    app = _app(index_dir, tmp_path, verifiers=[partial])
    with TestClient(app) as c:
        key = "c" * 28  # test owner key (low entropy on purpose)
        a1 = _events(c.post("/api/ask", json={"q": "구름빵 창업자는?", "owner_key": key}).text)[-1][1]["answer_id"]
        a2 = _events(c.post("/api/ask", json={"q": "그 다음은?", "history": [{"answer_id": a1}],
                                              "owner_key": key}).text)[-1][1]["answer_id"]
        assert c.get(f"/api/answers/{a1}").json()["quality"] == "partial"
        tid = c.post("/api/threads", json={"answer_id": a2, "owner_key": key}).json()["thread_id"]
        assert [t["quality"] for t in c.get(f"/api/threads/{tid}").json()["turns"]] == ["partial", "partial"]


def test_sec_l4_migration_adds_quality_and_keeps_rows(tmp_path):
    d = tmp_path / "st"
    st = AnswerStore(str(d))
    now = time.time()
    rec = {"answer_id": "oldAnswer001", "created_ts": now, "q": "질문", "channel": "all", "from": None, "to": None,
           "answer": "답", "sources": [], "followups": []}
    st.put(rec)
    st._con.execute("UPDATE answers SET quality = NULL")
    st.close()
    st = AnswerStore(str(d))  # idempotent second open
    assert st.get("oldAnswer001")["quality"] is None
    st.put({**rec, "answer_id": "newAnswer001", "quality": {"quality": "unverified", "flags": []}})
    st.put({**rec, "answer_id": "newAnswer002", "quality": "bogus"})
    assert st.get("newAnswer001")["quality"] == "unverified"
    assert st.get("newAnswer002")["quality"] is None
    assert st._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 3


# ---------------------------------------------------------------- security I1: error log path


def test_sec_i1_unhandled_error_log_uses_the_route_template(index_dir, tmp_path, caplog):
    from fastapi.testclient import TestClient

    app = _app(index_dir, tmp_path)

    def boom(answer_id):
        raise RuntimeError("x")

    with TestClient(app, raise_server_exceptions=False) as c:
        app.state.store.get = boom
        with caplog.at_level(logging.ERROR):
            r = c.get("/api/answers/secretAnswer1")
    assert r.status_code == 500
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "secretAnswer1" not in text and "/api/answers/{answer_id}" in text


# ---------------------------------------------------------------- U+FFFD / control characters


def test_model_text_is_cleaned_in_stream_and_complete():
    sse = ('data: {"choices":[{"delta":{"content":"99도씨 \ufffd째깍"}}]}\n\n'
           'data: {"choices":[{"delta":{"content":"악어\u0007 \ufffd"}}]}\n\n'
           'data: [DONE]\n\n').encode("utf-8")
    c = _llm(lambda request: httpx.Response(200, content=sse, headers={"content-type": "text/event-stream"}))
    assert "".join(asyncio.run(_drain(c))) == "99도씨 째깍악어 "
    c = _llm(lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "토스\ufffd 규제\x00"}}]}))
    assert asyncio.run(c.complete([{"role": "user", "content": "q"}])) == "토스 규제"


def test_multibyte_character_split_across_network_chunks_is_reassembled():
    body = 'data: {"choices":[{"delta":{"content":"째깍악어"}}]}\n\ndata: [DONE]\n\n'.encode("utf-8")
    cut = body.index("깍".encode("utf-8")) + 1  # inside the 3-byte character

    class Split(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield body[:cut]
            await asyncio.sleep(0.01)
            yield body[cut:]

    c = _llm(lambda request: httpx.Response(200, stream=Split()))  # no charset in the headers
    assert "".join(asyncio.run(_drain(c))) == "째깍악어"


def test_rewrite_output_with_replacement_char_is_cleaned(index_dir, tmp_path):
    llm = FakeLLM(rewrite="99도씨 \ufffd째깍악어 투자")
    with make_client(index_dir, tmp_path, llm=llm) as c:
        a1 = _events(c.post("/api/ask", json={"q": "구름빵 창업자는?"}).text)[-1][1]["answer_id"]
        ev = _events(c.post("/api/ask", json={"q": "그 다음은?", "history": [{"answer_id": a1}]}).text)
        assert ev[0][1]["search_q"] == "99도씨 째깍악어 투자"


# ---------------------------------------------------------------- owner key (thread-share privacy)

# Test owner keys: valid format, low entropy on purpose (not secrets).
KEY_A = "a" * 22 + "-owner-A"
KEY_B = "b" * 22 + "_owner_B"


def _ask_id(c, q, key=None, history=None):
    body = {"q": q}
    if key is not None:
        body["owner_key"] = key
    if history:
        body["history"] = [{"answer_id": h} for h in history]
    ev = _events(c.post("/api/ask", json=body).text)
    return ev[-1][1]["answer_id"], ev


def _mint(c, aid, key=None):
    body = {"answer_id": aid}
    if key is not None:
        body["owner_key"] = key
    return c.post("/api/threads", json=body)


def test_owner_key_required_to_mint_a_thread_share(index_dir, tmp_path):
    with make_client(index_dir, tmp_path) as c:
        a1, _ = _ask_id(c, "구름빵 창업자는?", KEY_A)
        a2, _ = _ask_id(c, "그 다음은?", KEY_A, [a1])
        for r in (_mint(c, a2), _mint(c, a2, KEY_B), _mint(c, a2, "short"), _mint(c, a2, 123)):
            assert r.status_code == 404 and r.json()["error"] == "not_found"  # same as an unknown id
        r = _mint(c, a2, KEY_A)
        assert r.status_code == 200 and r.json()["turns"] == 2
        th = c.get(f"/api/threads/{r.json()['thread_id']}").json()
        assert [t["answer_id"] for t in th["turns"]] == [a1, a2]
        assert all("owner_hash" not in t and "owner_key" not in t for t in th["turns"])
        assert "owner_hash" not in c.get(f"/api/answers/{a2}").json()
        # Answers asked without a key (NULL owner) can never be shared as a thread.
        n1, _ = _ask_id(c, "투자 유치 이야기는?")
        assert n1 and _mint(c, n1).status_code == 404 and _mint(c, n1, KEY_A).status_code == 404
        # A malformed key on ask is a 400, not silently ignored.
        assert c.post("/api/ask", json={"q": "구름빵", "owner_key": "bad key!"}).status_code == 400


def test_foreign_ancestor_truncates_the_thread(index_dir, tmp_path):
    with make_client(index_dir, tmp_path) as c:
        a1, _ = _ask_id(c, "구름빵 창업자는?", KEY_A)
        a2, _ = _ask_id(c, "그 사람은 어떻게 극복했어?", KEY_A, [a1])
        # B continues A's answer, then shares its own leaf: A's turns stay hidden.
        b3, _ = _ask_id(c, "그 다음에는?", KEY_B, [a1, a2])
        r = _mint(c, b3, KEY_B)
        assert r.status_code == 200 and r.json()["turns"] == 1
        th = c.get(f"/api/threads/{r.json()['thread_id']}").json()
        assert [t["answer_id"] for t in th["turns"]] == [b3] and th["truncated"] is True
        # The walk is computed when the thread is read, not when the share was minted.
        tid = _mint(c, a2, KEY_A).json()["thread_id"]
        assert len(c.get(f"/api/threads/{tid}").json()["turns"]) == 2
        c.app.state.store._con.execute("UPDATE answers SET owner_hash = NULL WHERE id = ?", (a1,))
        th = c.get(f"/api/threads/{tid}").json()
        assert [t["answer_id"] for t in th["turns"]] == [a2] and th["truncated"] is True


def test_cache_hit_by_another_owner_gets_its_own_answer_id(index_dir, tmp_path):
    llm = FakeLLM()
    with make_client(index_dir, tmp_path, llm=llm) as c:
        q = "구름빵 창업자는 어떻게 실패를 극복했나?"
        a, ev_a = _ask_id(c, q, KEY_A)
        b, ev_b = _ask_id(c, q, KEY_B)
        assert ev_b[-1][1]["cached"] is True and llm.stream_calls == 1
        assert b and b != a and ev_b[0][1]["answer_id"] == b
        rec_a, rec_b = c.get(f"/api/answers/{a}").json(), c.get(f"/api/answers/{b}").json()
        assert rec_b["turn"] == 1 and rec_b["answer"] == rec_a["answer"] and rec_b["sources"] == rec_a["sources"]
        assert rec_b["quality"] == rec_a["quality"]
        st = c.app.state.store
        assert st.get(a)["owner_hash"] != st.get(b)["owner_hash"]
        assert _mint(c, b, KEY_B).status_code == 200 and _mint(c, b, KEY_A).status_code == 404
        assert _ask_id(c, q, KEY_B)[0] == b   # one copy per owner
        assert _ask_id(c, q, KEY_A)[0] == a   # the owner gets the original
        assert _ask_id(c, q)[0] == a          # no key: unchanged behaviour


def test_migration_v6_is_idempotent(tmp_path):
    d = tmp_path / "st"
    st = AnswerStore(str(d))
    assert st._con.execute("PRAGMA user_version").fetchone()[0] == 7  # v7: persona_id
    st.put({"answer_id": "keepMe000001", "created_ts": time.time(), "q": "q", "channel": "all", "from": None,
            "to": None, "answer": "a", "sources": [], "followups": [], "owner_hash": "h"})
    assert migrate(st._con) == []  # already current: nothing added, rows kept
    st.close()
    st = AnswerStore(str(d))
    assert st.get("keepMe000001")["owner_hash"] == "h"
    cols = [r[1] for r in st._con.execute("PRAGMA table_info(answers)")]
    assert cols.count("owner_hash") == 1


def test_raw_owner_key_is_never_stored_or_logged(index_dir, tmp_path, caplog):
    state = tmp_path / "state"
    with caplog.at_level(logging.DEBUG):
        with make_client(index_dir, tmp_path, state_dir=str(state)) as c:
            a1, _ = _ask_id(c, "구름빵 창업자는?", KEY_A)
            a2, _ = _ask_id(c, "그 다음은?", KEY_A, [a1])
            r = _mint(c, a2, KEY_A)
            assert r.status_code == 200 and KEY_A not in r.text
            assert _mint(c, a2, KEY_B).status_code == 404
            c.post("/api/ask", json={"q": "구름빵", "owner_key": "bad key!" + KEY_B})
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    for key in (KEY_A, KEY_B):
        assert key not in text
        for f in state.iterdir():
            assert key.encode() not in f.read_bytes()
