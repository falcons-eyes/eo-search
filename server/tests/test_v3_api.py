"""v3 API and reliability tests: pagination, threads, migration, readiness, request ids,
busy handling, disconnects, SSE pings/status, verifier hook and FTS fallback."""

import asyncio
import json
import logging
import sqlite3
import time

import httpx
import pytest
from conftest import FakeEmbedder, FakeLLM, make_client
from test_search_api import _events

from eo_search.api import AnswerDraft, create_app, page_info
from eo_search.config import Settings
from eo_search.index import SearchIndex
from eo_search.llm import LLMClient
from eo_search.store import AnswerStore

Q = "구름빵 실패 고객 투자 bankruptcy"

# ---------------------------------------------------------------- request id, errors, logs


def test_request_id_on_every_response(client):
    seen = set()
    for r in (client.get("/api/health"), client.get("/api/search", params={"q": "투자"}),
              client.get("/api/nope"), client.get("/api/search", params={"q": ""})):
        rid = r.headers["x-request-id"]
        assert len(rid) == 16 and rid not in seen
        seen.add(rid)
    r = client.get("/api/answers/doesNotExist1")
    assert r.json() == {"error": "not_found", "request_id": r.headers["x-request-id"]}
    r = client.get("/api/search", params={"q": "a"}, headers={"Origin": "https://example.github.io"})
    assert "x-request-id" in r.headers["access-control-expose-headers"].lower()
    assert r.headers["x-content-type-options"] == "nosniff" and r.headers["referrer-policy"] == "no-referrer"


def test_unhandled_error_is_json_500_with_request_id_and_cors(index_dir, tmp_path):
    with make_client(index_dir, tmp_path) as c:
        def boom(*a, **kw):
            raise RuntimeError("secret detail")

        c.app.state.catalog.suggest = boom
        r = c.get("/api/suggest", params={"q": "구름"}, headers={"Origin": "https://example.github.io"})
        assert r.status_code == 500
        assert r.json() == {"error": "internal", "request_id": r.headers["x-request-id"]}
        assert r.headers.get("access-control-allow-origin") == "https://example.github.io"
        assert "secret" not in r.text


def test_access_log_line_has_no_ip_or_query(index_dir, tmp_path, caplog):
    caplog.set_level(logging.INFO, logger="eo_search.access")
    with make_client(index_dir, tmp_path) as c:
        r = c.get("/api/search", params={"q": "비밀질문XYZ"}, headers={"CF-Connecting-IP": "198.51.100.99"})
        c.get(f"/api/answers/{'a' * 11}")
    lines = [rec.getMessage() for rec in caplog.records if rec.name == "eo_search.access"]
    assert any(f"rid={r.headers['x-request-id']} GET /api/search status=200" in ln for ln in lines)
    assert any("GET /api/answers/{answer_id} status=404" in ln for ln in lines)
    text = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "198.51.100.99" not in text and "비밀질문XYZ" not in text and "testclient" not in text


# ---------------------------------------------------------------- readiness


def test_ready_ok(client):
    r = client.get("/api/ready")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "index": True, "store": True, "llm": "ok", "search": "ok"}


def test_ready_reports_missing_store_and_llm_down(index_dir, tmp_path):
    bad = tmp_path / "not-a-dir"
    bad.write_text("x")  # the store cannot be created under a file
    with make_client(index_dir, tmp_path, state_dir=str(bad), llm=LLMClient(Settings())) as c:
        r = c.get("/api/ready")
        assert r.status_code == 503 and r.json()["ok"] is False and r.json()["store"] is False
        assert r.json()["llm"] == "down" and r.json()["index"] is True
        assert c.get("/api/health").status_code == 200  # health is unchanged


def test_ready_is_rate_limited_except_for_loopback(index_dir, tmp_path):
    """Security L3: public callers get a small bucket; the container healthcheck
    (loopback) is never limited."""
    with make_client(index_dir, tmp_path, rate_ready_per_min=5, trust_cf_header=False) as c:
        codes = [c.get("/api/ready").status_code for _ in range(8)]
        assert codes[:5] == [200] * 5 and codes[5:] == [429] * 3
        from fastapi.testclient import TestClient

        lb = TestClient(c.app, client=("127.0.0.1", 40000))  # same app, loopback peer
        assert all(lb.get("/api/ready").status_code == 200 for _ in range(20))


def test_ready_llm_field_hides_queue_load(index_dir, tmp_path):
    """Security L3: `llm` is ok|down only; a full queue never shows as degraded."""
    with make_client(index_dir, tmp_path, llm_concurrency=1, llm_max_queue=0) as c:
        g = c.app.state.llm_gate
        g.in_use = 1  # pretend a slot is held and the (empty) queue is full
        try:
            assert g.saturated()
            assert c.get("/api/ready").json()["llm"] == "ok"
        finally:
            g.in_use = 0


def test_ready_probes_are_cached_and_off_the_event_loop(index_dir, tmp_path):
    with make_client(index_dir, tmp_path) as c:
        st = c.app.state.store
        calls = {"n": 0}
        orig = st.ping

        def counting_ping():
            calls["n"] += 1
            return orig()

        st.ping = counting_ping
        for _ in range(10):
            assert c.get("/api/ready").status_code == 200
        assert calls["n"] <= 1  # at most one real probe per READY_TTL


def test_ready_without_index_is_503():
    app = create_app(Settings(state_dir=""), index=None, llm=FakeLLM())
    from fastapi.testclient import TestClient

    c = TestClient(app)  # no lifespan: index never loads
    r = c.get("/api/ready")
    assert r.status_code == 503 and r.json()["index"] is False and r.json()["ok"] is False


# ---------------------------------------------------------------- pagination


def test_page_info_math():
    assert page_info(200, 180, 10, 190, True) == {"total": 200, "total_capped": True, "offset": 180,
                                                 "next_offset": 190, "has_more": True}
    assert page_info(200, 190, 10, 190, True)["next_offset"] is None
    # Review L8 (not changed): clamping next_offset to 190 would make a client that appends
    # pages show results 190-194 twice, so an odd offset simply ends at 194.
    assert page_info(200, 185, 10, 190)["has_more"] is False       # next offset 195 > 190
    assert page_info(137, 120, 30, 190)["has_more"] is False       # last page
    assert page_info(0, 0, 10, 190) == {"total": 0, "total_capped": False, "offset": 0, "next_offset": None,
                                        "has_more": False}
    assert page_info(993, 0, 24)["next_offset"] == 24


def test_search_pages_walk_the_whole_pool(client):
    first = client.get("/api/search", params={"q": Q, "k": 2}).json()
    total = first["total"]
    assert first["offset"] == 0 and first["total_capped"] is False and total > 2
    assert first["next_offset"] == 2 and first["has_more"] is True
    seen, ns, offset = [], [], 0
    while offset is not None:
        body = client.get("/api/search", params={"q": Q, "k": 2, "offset": offset}).json()
        assert body["total"] == total and body["offset"] == offset
        seen += [r["chunk_id"] for r in body["results"]]
        ns += [r["n"] for r in body["results"]]
        offset = body["next_offset"]
        assert body["has_more"] is (offset is not None)
    assert len(seen) == total == len(set(seen)) and ns == list(range(1, total + 1))
    whole = client.get("/api/search", params={"q": Q, "k": 30}).json()
    assert [r["chunk_id"] for r in whole["results"]] == seen
    past = client.get("/api/search", params={"q": Q, "k": 5, "offset": 150}).json()
    assert past["results"] == [] and past["has_more"] is False and past["next_offset"] is None
    assert client.get("/api/search", params={"q": Q, "k": 30, "offset": 190}).status_code == 200


def test_search_date_sort_pages_are_consistent(client):
    pages = [client.get("/api/search", params={"q": Q, "k": 3, "offset": o, "sort": "newest"}).json()
             for o in (0, 3, 6)]
    dates = [r["upload_date"] for p in pages for r in p["results"]]
    assert dates == sorted(dates, reverse=True) and pages[0]["total"] == pages[2]["total"]


def test_search_group_pagination(client):
    body = client.get("/api/search", params={"q": Q, "group": "video", "k": 2}).json()
    total = body["total"]
    assert total == 4 and body["next_offset"] == 2 and body["has_more"] is True
    rest = client.get("/api/search", params={"q": Q, "group": "video", "k": 2, "offset": 2}).json()
    vids = [g["video"]["video_id"] for g in body["groups"] + rest["groups"]]
    assert len(set(vids)) == 4 and rest["has_more"] is False and rest["next_offset"] is None
    assert rest["groups"][0]["moments"][0]["n"] == 1  # n restarts per response
    assert client.get("/api/search", params={"q": Q, "group": "video", "offset": 90}).status_code == 200
    assert client.get("/api/search", params={"q": Q, "group": "video", "offset": 91}).status_code == 400


def test_videos_pagination(client):
    body = client.get("/api/videos", params={"limit": 3}).json()
    assert body["total"] == 4 and body["offset"] == 0 and body["next_offset"] == 3 and body["has_more"] is True
    body2 = client.get("/api/videos", params={"limit": 3, "offset": 3}).json()
    assert len(body2["items"]) == 1 and body2["next_offset"] is None and body2["has_more"] is False
    assert client.get("/api/videos", params={"limit": 60}).status_code == 200


# ---------------------------------------------------------------- threads


OWNER = "testOwnerKey_0123456789abcdef"
OTHER = "otherOwnerKey-0123456789abcdef"


def _ask(c, q, history=None, status=False, owner=OWNER):
    body = {"q": q}
    if owner is not None:
        body["owner_key"] = owner
    if history is not None:
        body["history"] = history
    return _events(c.post("/api/ask", json=body).text, status=status)


def test_thread_parent_and_turn(client):
    e1 = _ask(client, "구름빵 창업자는 누구인가요?")
    a1 = e1[-1][1]["answer_id"]
    assert e1[-1][1]["parent_id"] is None
    e2 = _ask(client, "그 사람은 어떻게 극복했어?", [{"answer_id": a1}])
    a2 = e2[-1][1]["answer_id"]
    assert a2 and e2[-1][1]["parent_id"] == a1
    e3 = _ask(client, "그 다음에는?", [{"answer_id": a1}, {"answer_id": a2}])
    a3 = e3[-1][1]["answer_id"]
    rec = client.get(f"/api/answers/{a3}").json()
    assert rec["turn"] == 3
    assert "parent_id" not in rec  # security L1: one answer does not point at earlier turns
    assert client.get(f"/api/answers/{a1}").json()["turn"] == 1
    share = client.post("/api/threads", json={"answer_id": a3, "owner_key": OWNER}).json()
    tid = share["thread_id"]
    assert share["turns"] == 3 and tid not in (a1, a2, a3)
    th = client.get(f"/api/threads/{tid}").json()
    assert th["thread_id"] == tid and th["truncated"] is False
    assert [t["answer_id"] for t in th["turns"]] == [a1, a2, a3]
    assert [t["turn"] for t in th["turns"]] == [1, 2, 3]
    assert set(th["turns"][0]) == set(rec)
    # Sharing the middle of a thread shares the part up to it.
    tid2 = client.post("/api/threads", json={"answer_id": a2, "owner_key": OWNER}).json()["thread_id"]
    assert [t["answer_id"] for t in client.get(f"/api/threads/{tid2}").json()["turns"]] == [a1, a2]
    assert client.get("/api/threads/doesNotExist1").status_code == 404
    assert client.get("/api/threads/bad!id").status_code == 404


def test_answer_id_does_not_open_a_thread_only_the_minted_share_id_does(client):
    """Privacy: an answer id (a "this answer only" link) must not expose earlier turns."""
    a1 = _ask(client, "구름빵 창업자는 누구인가요?")[-1][1]["answer_id"]
    a2 = _ask(client, "그 사람은 어떻게 극복했어?", [{"answer_id": a1}])[-1][1]["answer_id"]
    for aid in (a1, a2):
        r = client.get(f"/api/threads/{aid}")
        assert r.status_code == 404 and r.json()["error"] == "not_found"
    first = client.post("/api/threads", json={"answer_id": a2, "owner_key": OWNER})
    again = client.post("/api/threads", json={"answer_id": a2, "owner_key": OWNER})
    assert first.status_code == 200 and first.json() == again.json()  # idempotent
    tid = first.json()["thread_id"]
    assert 12 <= len(tid) <= 16 and all(ch.isalnum() or ch in "-_" for ch in tid)
    assert client.get(f"/api/threads/{tid}").status_code == 200
    # Unknown answers, bad bodies, oversized bodies.
    assert client.post("/api/threads", json={"answer_id": "doesNotExist1", "owner_key": OWNER}).status_code == 404
    assert client.post("/api/threads", json={"answer_id": 5}).status_code == 400
    assert client.post("/api/threads", content=b"not json", headers={"content-type": "application/json"}).status_code == 400
    big = json.dumps({"answer_id": a2, "pad": "x" * 2000})
    assert client.post("/api/threads", content=big, headers={"content-type": "application/json"}).status_code == 413


def test_thread_shares_expire_with_answers_and_survive_restart(tmp_path):
    st = AnswerStore(str(tmp_path / "st"), days=30)
    now = time.time()
    st.put({"answer_id": "answerOne001", "created_ts": now, "q": "질문", "channel": "all", "from": None,
            "to": None, "answer": "답", "sources": [], "followups": []})
    st.put({"answer_id": "answerOne001", "created_ts": now, "q": "질문", "channel": "all", "from": None,
            "to": None, "answer": "답", "sources": [], "followups": [], "owner_hash": "h1"})
    tid = st.share_thread("answerOne001", "h1")["thread_id"]
    st.close()
    st = AnswerStore(str(tmp_path / "st"), days=30)  # migration is idempotent; shares kept
    assert st.share_thread("answerOne001", "h1")["thread_id"] == tid
    assert st.shared_thread(tid)["turns"][0]["answer_id"] == "answerOne001"
    assert st.shared_thread("answerOne001") is None
    st._con.execute("UPDATE thread_shares SET created_at = ?", (int(now - 31 * 86400),))
    st.purge()
    assert st._con.execute("SELECT COUNT(*) FROM thread_shares").fetchone()[0] == 0
    assert st.shared_thread(tid) is None


def test_parent_must_be_a_stored_answer(client):
    a1 = _ask(client, "구름빵 창업자는 누구인가요?")[-1][1]["answer_id"]
    # The last history entry is unknown: no parent even though an earlier one is known.
    e = _ask(client, "그 사람은?", [{"answer_id": a1}, {"answer_id": "unknownId123"}])
    aid = e[-1][1]["answer_id"]
    assert aid and e[-1][1]["parent_id"] is None
    assert client.get(f"/api/answers/{aid}").json()["turn"] == 1
    # Legacy history: nothing stored, no parent.
    e = _ask(client, "그 사람은?", [{"q": "x", "a": "y"}])
    assert e[-1][1]["answer_id"] is None and e[-1][1]["parent_id"] is None


def test_thread_truncation(tmp_path):
    st = AnswerStore(str(tmp_path / "s"))
    now = time.time()
    ids = [f"chain{i:06d}" for i in range(13)]
    for i, aid in enumerate(ids):
        st.put({"answer_id": aid, "created_ts": now - 100 + i, "q": f"q{i}", "channel": "all", "from": None,
                "to": None, "answer": "a", "sources": [], "followups": [], "parent_id": ids[i - 1] if i else None,
                "turn": i + 1, "owner_hash": "h1"})
    th = st.thread(ids[-1])
    assert len(th["turns"]) == 10 and th["truncated"] is True and th["turns"][-1]["answer_id"] == ids[-1]
    assert th["thread_id"] == ids[3]
    assert st.thread(ids[2]) == {"thread_id": ids[0], "truncated": False, "turns": [st.get(i) for i in ids[:3]]}
    # An expired turn in the middle cuts the thread there.
    st._con.execute("UPDATE answers SET created_at = 0 WHERE id = ?", (ids[8],))
    th = st.thread(ids[10])
    assert [t["answer_id"] for t in th["turns"]] == ids[9:11] and th["truncated"] is True
    st.close()


# ---------------------------------------------------------------- migration


V2_SCHEMA = """
CREATE TABLE answers (
  id TEXT PRIMARY KEY, created_at INTEGER NOT NULL, q TEXT NOT NULL, channel TEXT NOT NULL,
  date_from TEXT, date_to TEXT, answer TEXT NOT NULL, sources TEXT NOT NULL, followups TEXT NOT NULL
);
CREATE INDEX answers_created ON answers(created_at);
"""


def test_migration_from_v2_schema_keeps_rows_and_is_idempotent(tmp_path):
    d = tmp_path / "state"
    d.mkdir()
    con = sqlite3.connect(d / "answers.sqlite")
    con.executescript(V2_SCHEMA)
    now = int(time.time())
    src = json.dumps([{"n": 1, "snippet": "가상의 발췌"}], ensure_ascii=False)
    con.executemany("INSERT INTO answers VALUES (?,?,?,?,?,?,?,?,?)", [
        ("oldAnswer001", now - 60, "질문1", "all", None, None, "답1 [1]", src, "[]"),
        ("oldAnswer002", now - 30, "질문2", "ko", "2020", "2024", "답2 [1]", src, '["후속"]'),
    ])
    con.commit()
    con.close()

    st = AnswerStore(str(d))
    cols = [r[1] for r in st._con.execute("PRAGMA table_info(answers)")]
    assert cols[-5:] == ["parent_id", "turn", "quality", "owner_hash", "persona_id"]
    assert st._con.execute("PRAGMA user_version").fetchone()[0] == 7
    assert st._con.execute("SELECT name FROM sqlite_master WHERE name = 'thread_shares'").fetchone()
    rec = st.get("oldAnswer002")
    assert rec["q"] == "질문2" and rec["from"] == "2020" and rec["followups"] == ["후속"]
    assert rec["parent_id"] is None and rec["turn"] == 1
    assert st.thread("oldAnswer001")["turns"][0]["turn"] == 1
    st.put({"answer_id": "newAnswer01", "created_ts": now, "q": "후속", "channel": "all", "from": None, "to": None,
            "answer": "답3", "sources": [], "followups": [], "parent_id": "oldAnswer002", "turn": 2})
    st.close()

    st = AnswerStore(str(d))  # second start: nothing to migrate, nothing lost
    assert st._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 3
    # Rows from before v6 have no owner, so a thread never reaches past its own turn.
    th = st.thread("newAnswer01")
    assert [t["answer_id"] for t in th["turns"]] == ["newAnswer01"] and th["truncated"] is True
    assert st._con.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert st._con.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    st.close()


def test_store_purge_deletes_expired(tmp_path):
    st = AnswerStore(str(tmp_path / "s"), days=1)
    for i, age in enumerate((10, 2 * 86400)):
        st.put({"answer_id": f"purgeTest{i:03d}", "created_ts": time.time() - age, "q": "q", "channel": "all",
                "from": None, "to": None, "answer": "a", "sources": [], "followups": []})
    assert st.purge() == 1
    assert st.get("purgeTest000") is not None
    st.close()


# ---------------------------------------------------------------- ask: status, ping, busy, breaker, disconnect


def test_ask_status_events_and_parent_in_done(client):
    ev = _ask(client, "구름빵 창업자는 어떻게 실패를 극복했나?", status=True)
    names = [e for e, _ in ev]
    stages = [d["stage"] for e, d in ev if e == "status"]
    assert stages == ["searching", "generating"]
    assert names[:4] == ["status", "meta", "sources", "status"] and names[-1] == "done"
    assert "parent_id" in ev[-1][1]
    a1 = ev[-1][1]["answer_id"]
    ev = _ask(client, "그 사람은?", [{"answer_id": a1}], status=True)
    assert [d["stage"] for e, d in ev if e == "status"] == ["rewriting", "searching", "generating"]


class SlowLLM(FakeLLM):
    def __init__(self, delay=0.3, n=3, **kw):
        super().__init__(**kw)
        self.delay, self.n = delay, n
        self.closed = 0

    async def stream(self, messages, temperature=None):
        self.stream_calls += 1
        try:
            for i in range(self.n):
                await asyncio.sleep(self.delay)
                yield f"조각{i} "
        finally:
            self.closed += 1


def test_ping_comments_while_waiting(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, llm=SlowLLM(delay=0.15, n=2), sse_ping_interval=0.05) as c:
        text = c.post("/api/ask", json={"q": "구름빵 실패"}).text
    assert ": ping\n\n" in text
    assert [e for e, _ in _events(text)][-1] == "done"


def _app(index_dir, tmp_path, llm, **kw):
    base = dict(state_dir=str(tmp_path / "s"), rate_ask_per_min=1000, rate_ask_global_per_min=1000,
                llm_expected_answer_seconds=0, ask_max_inflight_per_client=0, search_max_inflight_per_client=0)
    base.update(kw)
    return create_app(Settings(**base), index=SearchIndex(index_dir, FakeEmbedder()), llm=llm)


def test_busy_before_streaming_is_503_with_retry_after(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, SlowLLM(delay=0.2, n=2), llm_concurrency=1, llm_max_queue=0)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            first = asyncio.create_task(c.post("/api/ask", json={"q": "구름빵 실패"}))
            for _ in range(100):
                await asyncio.sleep(0.01)
                if app.state.llm_gate.in_use:
                    break
            second = await c.post("/api/ask", json={"q": "투자자는 무엇을 봤나?"})
            return (await first), second, app

    first, second, app = asyncio.run(run())
    assert [e for e, _ in _events(first.text)][-1] == "done"
    assert second.status_code == 503
    assert second.json() == {"error": "busy", "request_id": second.headers["x-request-id"]}
    assert int(second.headers["retry-after"]) >= 1
    assert app.state.llm_gate.rejected == 1


def test_busy_while_queued_is_sse_error_after_sources(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, SlowLLM(delay=0.2, n=2), llm_concurrency=1, llm_max_queue=5,
                   llm_queue_timeout=0.05)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            first = asyncio.create_task(c.post("/api/ask", json={"q": "구름빵 실패"}))
            await asyncio.sleep(0.05)
            second = await c.post("/api/ask", json={"q": "투자자는 무엇을 봤나?"})
            await first
            return second

    r = asyncio.run(run())
    ev = _events(r.text)
    assert r.status_code == 200 and [e for e, _ in ev][:2] == ["meta", "sources"] and ev[1][1]["sources"]
    assert ev[-1][0] == "error" and ev[-1][1]["code"] == "busy" and ev[-1][1]["retry_after"] >= 1
    assert ev[-1][1]["request_id"] == r.headers["x-request-id"]


def test_llm_breaker_through_the_api(index_dir, tmp_path):
    calls = {"n": 0}

    def upstream(request):
        calls["n"] += 1
        return httpx.Response(500)

    s = dict(llm_base_url="http://llm.test/v1", llm_model="m", llm_breaker_failures=2, llm_breaker_reset=60,
             llm_retry_backoff=0.01, followups_enabled=False)
    llm = LLMClient(Settings(**s), transport=httpx.MockTransport(upstream))
    with make_client(index_dir, tmp_path, llm=llm, **s) as c:
        ev = _ask(c, "How did Moonbeam survive bankruptcy?")
        assert ev[1][0] == "sources" and ev[1][1]["sources"]  # search results still arrive
        assert ev[-1][0] == "error" and ev[-1][1]["code"] == "llm_unavailable"
        assert calls["n"] == 2  # one retry, then the breaker opens
        r = c.get("/api/ready").json()
        assert r["llm"] == "down" and r["ok"] is True  # search still works
        ev = _ask(c, "What did Moonbeam cut?")
        assert ev[-1][1]["code"] == "llm_unavailable" and ev[-1][1]["retry_after"] >= 1
        assert calls["n"] == 2  # failed fast, nothing sent upstream


def test_client_disconnect_stops_llm_and_frees_slot(index_dir, tmp_path):
    llm = SlowLLM(delay=0.02, n=500)

    async def run():
        app = _app(index_dir, tmp_path, llm, llm_concurrency=1)
        body = json.dumps({"q": "구름빵 실패"}).encode()
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
                 "scheme": "http", "path": "/api/ask", "raw_path": b"/api/ask", "query_string": b"",
                 "root_path": "", "client": ("127.0.0.1", 50000), "server": ("t", 80),
                 "headers": [(b"host", b"t"), (b"content-type", b"application/json"),
                             (b"content-length", str(len(body)).encode())]}
        state = {"body_sent": False, "tokens": 0, "chunks": []}
        enough = asyncio.Event()

        async def receive():
            if not state["body_sent"]:
                state["body_sent"] = True
                return {"type": "http.request", "body": body, "more_body": False}
            await enough.wait()
            return {"type": "http.disconnect"}

        async def send(msg):
            if msg["type"] == "http.response.body":
                state["chunks"].append(msg.get("body", b""))
                state["tokens"] += msg.get("body", b"").count(b"event: token")
                if state["tokens"] >= 3:
                    enough.set()

        await asyncio.wait_for(app(scope, receive, send), timeout=5)
        await asyncio.sleep(0.05)
        return app, state

    app, state = asyncio.run(run())
    text = b"".join(state["chunks"]).decode()
    assert "event: done" not in text and state["tokens"] < 20
    assert llm.closed == 1                       # the upstream generator was closed
    assert app.state.llm_gate.in_use == 0        # the slot was released
    assert app.state.llm_gate.waiting == 0 and app.state.llm_gate.reserved == 0


def test_burst_of_asks_is_refused_at_the_door(index_dir, tmp_path):
    async def run():
        app = _app(index_dir, tmp_path, SlowLLM(delay=0.05, n=2), llm_concurrency=1, llm_max_queue=1,
                   llm_queue_timeout=5)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
            rs = await asyncio.gather(*[c.post("/api/ask", json={"q": f"구름빵 실패 {i}"}) for i in range(4)])
        return rs, app

    rs, app = asyncio.run(run())
    codes = sorted(r.status_code for r in rs)
    assert codes == [200, 200, 503, 503]  # 1 slot + 1 queue place; the rest at once
    assert all(int(r.headers["retry-after"]) >= 1 for r in rs if r.status_code == 503)
    assert all([e for e, _ in _events(r.text)][-1] == "done" for r in rs if r.status_code == 200)
    g = app.state.llm_gate
    assert g.reserved == 0 and g.in_use == 0 and g.waiting == 0


def test_query_batcher_batches_concurrent_queries_and_passes_errors():
    import threading

    import numpy as np

    from eo_search.embed import QueryBatcher

    calls = []
    gate = threading.Event()

    def encode(texts):
        calls.append(list(texts))
        gate.wait(1)  # the first call blocks so that the others queue up behind it
        if "bad" in texts:
            raise RuntimeError("boom")
        return np.array([[float(len(t))] for t in texts])

    qb = QueryBatcher(encode, max_batch=8)
    out = {}

    def worker(t):
        try:
            out[t] = qb.encode_one(t)
        except RuntimeError:
            out[t] = "error"

    texts = ["a", "bb", "ccc", "dddd", "eeeee", "ffffff"]
    ts = [threading.Thread(target=worker, args=(t,)) for t in texts]
    ts[0].start()
    time.sleep(0.05)
    for t in ts[1:]:
        t.start()
    time.sleep(0.05)
    gate.set()
    for t in ts:
        t.join(2)
    assert {t: float(out[t][0]) for t in texts} == {t: float(len(t)) for t in texts}
    assert len(calls) == 2 and sorted(calls[1]) == texts[1:]  # 5 queued queries -> one forward pass
    ts = [threading.Thread(target=worker, args=(t,)) for t in ("bad", "x")]
    gate.clear()
    for t in ts:
        t.start()
    gate.set()
    for t in ts:
        t.join(2)
    assert out["bad"] == "error"


# ---------------------------------------------------------------- verifier hook


def test_verifier_can_veto_storing_and_add_events(index_dir, tmp_path):
    seen = []

    def veto(draft: AnswerDraft):
        seen.append(draft)
        draft.persist = False
        draft.followups = False
        draft.flags["quality"] = "low"
        draft.events.append(("verify", {"quality": "low"}))

    with make_client(index_dir, tmp_path) as c:
        c.app.state.verifiers.append(veto)
        ev = _ask(c, "구름빵 창업자는 어떻게 실패를 극복했나?")
        names = [e for e, _ in ev]
        assert "verify" in names and "followups" not in names and ev[-1][1]["answer_id"] is None
        assert seen[0].answer == "가상의 답변입니다 [1]." and len(seen[0].hits) == len(seen[0].sources)
        assert c.app.state.store._con.execute("SELECT COUNT(*) FROM answers").fetchone()[0] == 0
        # Not cached either.
        calls = c.app.state.llm.stream_calls
        _ask(c, "구름빵 창업자는 어떻게 실패를 극복했나?")
        assert c.app.state.llm.stream_calls == calls + 1


def test_failing_verifier_does_not_break_the_answer(index_dir, tmp_path):
    async def broken(draft):
        raise ValueError("bug")

    with make_client(index_dir, tmp_path) as c:
        c.app.state.verifiers.append(broken)
        ev = _ask(c, "구름빵 창업자는 어떻게 실패를 극복했나?")
        assert ev[-1][0] == "done" and ev[-1][1]["answer_id"] is None


# ---------------------------------------------------------------- degradation


class BrokenEmbedder(FakeEmbedder):
    fail = True

    def encode(self, texts, batch_size=16):
        if self.fail:
            raise RuntimeError("model crashed")
        return super().encode(texts, batch_size)


def test_dense_failure_falls_back_to_fulltext(index_dir, tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="eo_search.index")
    emb = BrokenEmbedder()
    idx = SearchIndex(index_dir, emb)
    from fastapi.testclient import TestClient

    with TestClient(create_app(Settings(state_dir=str(tmp_path / "s")), index=idx, llm=FakeLLM())) as c:
        r = c.get("/api/search", params={"q": "구름빵 실패"})
        assert r.status_code == 200 and r.json()["results"][0]["video_id"] == "AAAAAAAAAAA"
        assert c.get("/api/videos/AAAAAAAAAAA/moments", params={"q": "첫 고객"}).status_code == 200
        ev = _events(c.post("/api/ask", json={"q": "구름빵 창업자는 어떻게 실패를 극복했나?"}).text)
        assert ev[-1][0] == "done" and ev[1][1]["sources"]
        assert c.get("/api/ready").json()["search"] == "degraded"
        assert sum("using full-text search only" in rec.getMessage() for rec in caplog.records) == 1  # rate-limited
        emb.fail = False
        assert c.get("/api/search", params={"q": "구름빵 실패 다시"}).status_code == 200
        assert c.get("/api/ready").json()["search"] == "ok"


def test_search_busy_is_503(index_dir, tmp_path):
    with make_client(index_dir, tmp_path, search_concurrency=1, search_max_queue=0) as c:
        gate = c.app.state.search_gate
        gate.in_use = 1  # simulate a slot held by another request
        try:
            r = c.get("/api/search", params={"q": "투자"})
        finally:
            gate.in_use = 0
        assert r.status_code == 503 and r.json()["error"] == "busy" and int(r.headers["retry-after"]) >= 1


@pytest.mark.parametrize("path", ["/api/threads/abcdefghijkl"])
def test_threads_rate_limited(index_dir, tmp_path, path):
    with make_client(index_dir, tmp_path, rate_get_per_min=2) as c:
        codes = [c.get(path).status_code for _ in range(3)]
        assert codes[2] == 429 and c.get(path).headers.get("retry-after")


# ---------------------------------------------------------------- prompt-side integration


def test_default_verifier_and_quality_replayed_from_cache(client):
    from eo_search.verify import answer_verifier

    assert client.app.state.verifiers == [answer_verifier]
    q = {"q": "구름빵 창업자는 어떻게 실패를 극복했나?"}
    ev = _events(client.post("/api/ask", json=q).text)
    quality = [d for e, d in ev if e == "quality"]
    assert quality == [{"quality": "ok", "flags": []}] and ev[-1][1]["answer_id"]
    ev2 = _events(client.post("/api/ask", json=q).text)
    assert ev2[-1][1]["cached"] is True and [d for e, d in ev2 if e == "quality"] == quality
    names = [e for e, _ in ev2]
    assert names.index("quality") < names.index("followups")


def test_no_evidence_answer_is_not_stored_and_has_no_followups(index_dir, tmp_path):
    llm = FakeLLM(pieces=["제공된 영상 구간에서는 화성 이주 계획을 찾지 못했습니다."])
    with make_client(index_dir, tmp_path, llm=llm) as c:
        ev = _events(c.post("/api/ask", json={"q": "구름빵 창업자의 화성 이주 계획은?"}).text)
    names = [e for e, _ in ev]
    assert [d["quality"] for e, d in ev if e == "quality"] == ["no_evidence"]
    assert "followups" not in names and ev[-1][1]["answer_id"] is None


def test_english_question_is_expanded_for_retrieval_only(index_dir, tmp_path):
    llm = FakeLLM(expand="구름빵 실패")
    with make_client(index_dir, tmp_path, llm=llm) as c:
        ev = _events(c.post("/api/ask", json={"q": "Tell me about Gureumppang"}).text,
                     status=True)
    kinds = [k for k, _ in llm.complete_calls]
    assert kinds[0] == "expand" and "Search terms:" in llm.complete_calls[0][1][1]["content"]
    meta = next(d for e, d in ev if e == "meta")
    assert meta["search_q"] == "Tell me about Gureumppang"  # clean, un-expanded
    sources = next(d for e, d in ev if e == "sources")["sources"]
    assert sources[0]["video_id"] == "AAAAAAAAAAA"  # found through the Korean terms
    assert [d["stage"] for e, d in ev if e == "status"][0] == "rewriting"


def test_expansion_skipped_for_korean_disabled_or_failed(index_dir, tmp_path):
    llm = FakeLLM()
    with make_client(index_dir, tmp_path, llm=llm) as c:
        c.post("/api/ask", json={"q": "구름빵 창업자는 누구인가요?"})
    assert "expand" not in [k for k, _ in llm.complete_calls]
    llm = FakeLLM()
    with make_client(index_dir, tmp_path, llm=llm, expand_timeout=0) as c:
        c.post("/api/ask", json={"q": "How did Moonbeam survive?"})
    assert "expand" not in [k for k, _ in llm.complete_calls]
    llm = FakeLLM(expand='["not", "usable"]')  # rejected by parse_expansion
    with make_client(index_dir, tmp_path, llm=llm) as c:
        ev = _events(c.post("/api/ask", json={"q": "How did Moonbeam survive bankruptcy?"}).text)
    assert ev[-1][0] == "done" and ev[1][1]["sources"][0]["video_id"] == "BBBBBBBBBBB"
    with make_client(index_dir, tmp_path, llm=FakeLLM(complete_fail=True)) as c:
        ev = _events(c.post("/api/ask", json={"q": "How did Moonbeam survive bankruptcy?"}).text)
    assert ev[-1][0] == "done"
