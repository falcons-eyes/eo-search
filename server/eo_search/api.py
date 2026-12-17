"""HTTP API (see docs/API.md)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import math
import re
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import textproc
from .catalog import Catalog
from .config import Settings, get_settings
from .guard import ScriptGuard, VerbatimTracker, has_foreign
from .index import VIDEO_ID_RE, Filters, SearchIndex, parse_date_bound, to_source
from .llm import (
    LLMClient,
    LLMError,
    build_messages,
    followup_messages,
    parse_followups,
    repair_messages,
    rewrite_messages,
    trim_history,
)
from .store import AnswerCache, AnswerStore, iso, new_answer_id

log = logging.getLogger("eo_search")
# httpx logs every request URL at INFO; keep upstream details out of the logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

MAX_Q = 500
MAX_K_ASK = 12
MAX_K_SEARCH = 30
MAX_OFFSET = 50
MAX_SUGGEST_Q = 50
MAX_TITLE_Q = 100

Channel = Literal["all", "ko", "en"]

MESSAGES = {
    "no_sources": {
        "ko": "질문과 관련된 영상 구간을 찾지 못했습니다. 다른 표현으로 다시 검색해 보세요.",
        "en": "I couldn't find any video segments related to this question. Try rephrasing it.",
    },
    "busy": {
        "ko": "지금 요청이 많아 답변을 만들 수 없습니다. 잠시 후 다시 시도해 주세요.",
        "en": "The service is busy right now. Please try again in a moment.",
    },
    "failed": {
        "ko": "답변을 만드는 중 문제가 생겼습니다. 잠시 후 다시 시도해 주세요.",
        "en": "Something went wrong while generating the answer. Please try again later.",
    },
}


def _msg(key: str, lang: str) -> str:
    return MESSAGES[key]["ko" if lang == "ko" else "en"]


class BadRequest(Exception):
    pass


def _err(code: str, status: int, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status, headers=headers)


class RateLimiter:
    """Sliding-window limiter per (bucket, client key). In-memory, single process.

    The map is capped (least recently used keys are dropped) so that a flood of
    distinct addresses cannot grow memory without bound.
    """

    def __init__(self, max_keys: int = 100000) -> None:
        self._hits: OrderedDict[tuple[str, str], deque[float]] = OrderedDict()
        self.max_keys = max(100, max_keys)

    def check(self, bucket: str, key: str, limit: int, window: float = 60.0) -> int:
        """0 if allowed (and counted); otherwise seconds until the next request is allowed."""
        now = time.monotonic()
        k = (bucket, key)
        q = self._hits.get(k)
        if q is None:
            q = self._hits[k] = deque()
            while len(self._hits) > self.max_keys:
                self._hits.popitem(last=False)
        else:
            self._hits.move_to_end(k)
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return max(1, math.ceil(window - (now - q[0])))
        q.append(now)
        return 0

    def allow(self, bucket: str, key: str, limit: int, window: float = 60.0) -> bool:
        return self.check(bucket, key, limit, window) == 0


def client_key(ip: str) -> str:
    """Rate-limit key: the address itself for IPv4, its /64 network for IPv6."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if addr.version == 6:
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.ip_network(f"{addr}/64", strict=False))
    return str(addr)


def _proxy_matcher(spec: tuple[str, ...]):
    nets = []
    any_peer = private = False
    for item in spec:
        if item == "*":
            any_peer = True
        elif item.lower() == "private":
            private = True
        else:
            try:
                nets.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                log.warning("ignoring bad TRUSTED_PROXIES entry")

    def trusted(peer: str) -> bool:
        if any_peer:
            return True
        try:
            addr = ipaddress.ip_address(peer)
        except ValueError:
            return False
        if private and (addr.is_private or addr.is_loopback):
            return True
        return any(addr in n for n in nets)

    return trusted


class HistoryTurn(BaseModel):
    # Preferred: {"answer_id": ...}; the server loads question and answer from its store.
    # Legacy v1 form {"q", "a"} is accepted, but then the new answer is not stored.
    # Longer q/a values are accepted and cut (see llm.trim_history); the body cap bounds the total.
    answer_id: str | None = Field(default=None, max_length=32)
    q: str | None = Field(default=None, max_length=4000)
    a: str | None = Field(default=None, max_length=8000)


class AskBody(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    q: str = Field(min_length=1, max_length=MAX_Q)
    k: int = Field(default=8, ge=1, le=MAX_K_ASK)
    channel: Channel = "all"
    date_from: str | None = Field(default=None, alias="from", max_length=10)
    date_to: str | None = Field(default=None, alias="to", max_length=10)
    history: list[HistoryTurn] | None = Field(default=None, max_length=10)


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def make_filters(channel: str, date_from: str | None, date_to: str | None) -> Filters:
    if channel not in ("all", "ko", "en"):
        raise BadRequest("channel")
    try:
        f = Filters(channel=channel, date_from=parse_date_bound(date_from, False), date_to=parse_date_bound(date_to, True))
    except ValueError as e:
        raise BadRequest("date") from e
    if f.date_from and f.date_to and f.date_from > f.date_to:
        raise BadRequest("date range")
    return f


def _norm_q(q: str) -> str:
    return " ".join(textproc.normalize(q).split()).lower()


def _split_text(text: str, parts: int = 4) -> list[str]:
    if not text:
        return []
    size = max(1, math.ceil(len(text) / parts))
    return [text[i:i + size] for i in range(0, len(text), size)]


def _clean_rewrite(text: str) -> str:
    line = next((ln.strip() for ln in (text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"^(?:query|search query|검색어)\s*[:：]\s*", "", line, flags=re.I)
    line = line.strip().strip('"\'“”‘’`').strip()
    if not (1 <= len(line) <= 300) or has_foreign(line):
        return ""
    return line


def create_app(
    settings: Settings | None = None,
    index: SearchIndex | None = None,
    llm: LLMClient | None = None,
    store: AnswerStore | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.index is None:
            from .embed import Embedder

            t0 = time.monotonic()
            embedder = Embedder(settings.embed_model, settings.embed_max_len, settings.embed_threads)
            reranker = None
            if settings.rerank:
                from .rerank import Reranker

                reranker = Reranker(settings.rerank_model, settings.rerank_max_len, settings.embed_threads)
            idx = SearchIndex(settings.index_dir, embedder, reranker=reranker, rerank_top_n=settings.rerank_top_n)
            if idx.meta.get("embed_model") not in (None, settings.embed_model):
                raise RuntimeError("index was built with a different embedding model")
            # Warm up the tokenizer and the models so the first request is not slow.
            await run_in_threadpool(idx.search, "warm up 워밍업", 1, "all")
            idx.clear_caches()
            app.state.index = idx
            log.info("index loaded: %d videos, %d chunks, rerank=%s in %.1fs",
                     idx.n_videos, idx.n_chunks, idx.rerank_enabled, time.monotonic() - t0)
        if app.state.catalog is None:
            app.state.catalog = await run_in_threadpool(Catalog, app.state.index.videos)
        if app.state.channel_stats is None:
            app.state.channel_stats = app.state.index.channel_stats()
        if app.state.store is None and settings.state_dir:
            try:
                app.state.store = AnswerStore(settings.state_dir, settings.share_days, settings.share_max_rows)
            except Exception as e:  # noqa: BLE001 - sharing is optional
                log.warning("answer store disabled: %s", type(e).__name__)
        if app.state.llm is None:
            app.state.llm = LLMClient(settings)
        try:
            yield
        finally:
            await app.state.llm.aclose()
            if app.state.store is not None:
                app.state.store.close()

    app = FastAPI(title="eo-search", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.index = index
    app.state.catalog = Catalog(index.videos) if index is not None else None
    app.state.channel_stats = index.channel_stats() if index is not None else None
    app.state.llm = llm
    app.state.store = store
    app.state.cache = AnswerCache(settings.answer_cache_ttl, settings.answer_cache_size)
    app.state.limiter = RateLimiter(settings.rate_max_keys)
    app.state.llm_sem = asyncio.Semaphore(max(1, settings.llm_concurrency))
    proxy_trusted = _proxy_matcher(settings.trusted_proxies)

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After"],
            allow_credentials=False,
            max_age=600,
        )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl is None and request.method in ("POST", "PUT", "PATCH"):
            # Chunked bodies would bypass the size cap; browsers always send Content-Length,
            # and the HTTP server rejects bodies longer than the declared length.
            return _err("length_required", 411)
        if cl is not None:
            try:
                too_big = int(cl) > settings.max_body
            except ValueError:
                too_big = True
            if too_big:
                return _err("payload_too_large", 413)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        return _err("bad_request", 400)

    @app.exception_handler(BadRequest)
    async def on_bad_request(request: Request, exc: BadRequest):
        return _err("bad_request", 400)

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "bad_request", 413: "payload_too_large"}.get(exc.status_code, "internal")
        return _err(code, exc.status_code)

    @app.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return _err("internal", 500)

    def client_ip(request: Request) -> str:
        peer = request.client.host if request.client else "unknown"
        if settings.trust_cf_header and proxy_trusted(peer):
            cf = request.headers.get("cf-connecting-ip", "").strip()
            if cf:
                try:
                    return str(ipaddress.ip_address(cf))
                except ValueError:
                    pass
        return peer

    def rate_limited(request: Request, bucket: str, limit: int) -> JSONResponse | None:
        wait = app.state.limiter.check(bucket, client_key(client_ip(request)), limit)
        if wait:
            return _err("rate_limited", 429, {"Retry-After": str(wait)})
        return None

    def ask_rate_limited(request: Request) -> JSONResponse | None:
        if (r := rate_limited(request, "ask", settings.rate_ask_per_min)) is not None:
            return r
        wait = app.state.limiter.check("ask-global", "*", settings.rate_ask_global_per_min)
        if wait:
            return _err("rate_limited", 429, {"Retry-After": str(wait)})
        return None

    @asynccontextmanager
    async def llm_slot():
        """One of LLM_CONCURRENCY upstream slots; yields False if none frees up in time."""
        try:
            await asyncio.wait_for(app.state.llm_sem.acquire(), timeout=settings.llm_queue_timeout)
        except asyncio.TimeoutError:
            yield False
            return
        try:
            yield True
        finally:
            app.state.llm_sem.release()

    def ready_index() -> SearchIndex:
        idx = app.state.index
        if idx is None:
            raise RuntimeError("index not loaded")
        return idx

    def run_search(q: str, k: int, f: Filters) -> tuple[list, list[dict]]:
        idx = ready_index()
        hits = idx.search(q, k=k, filters=f)
        toks = textproc.query_tokens(q)
        return hits, [to_source(n, h, toks) for n, h in enumerate(hits, 1)]

    # ------------------------------------------------------------------ info

    @app.get("/api/health")
    async def health():
        idx = app.state.index
        if idx is None:
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True, "videos": idx.n_videos, "chunks": idx.n_chunks}

    @app.get("/api/meta")
    async def meta(request: Request):
        if (r := rate_limited(request, "meta", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        built = idx.meta.get("built_at")
        llm_ok = bool(getattr(app.state.llm, "configured", False))
        return {
            "videos": idx.n_videos,
            "chunks": idx.n_chunks,
            "channels": app.state.channel_stats or [],
            "indexed_at": iso(built) if isinstance(built, (int, float)) else None,
            "features": {
                "rerank": idx.rerank_enabled,
                "followups": settings.followups_enabled and settings.followups_timeout > 0 and llm_ok,
                "share": app.state.store is not None,
                "history": True,
            },
        }

    # ------------------------------------------------------------------ search

    @app.get("/api/search")
    async def search(
        request: Request,
        q: str = "",
        k: int = 10,
        offset: int = 0,
        channel: str = "all",
        date_from: str | None = Query(default=None, alias="from", max_length=10),
        date_to: str | None = Query(default=None, alias="to", max_length=10),
        sort: str = "relevance",
        group: str = "none",
    ):
        q = q.strip()
        if not (1 <= len(q) <= MAX_Q) or not (1 <= k <= MAX_K_SEARCH) or not (0 <= offset <= MAX_OFFSET):
            raise BadRequest("params")
        if sort not in ("relevance", "newest", "oldest") or group not in ("none", "video"):
            raise BadRequest("params")
        f = make_filters(channel, date_from, date_to)
        if (r := rate_limited(request, "search", settings.rate_search_per_min)) is not None:
            return r
        t0 = time.monotonic()

        def do() -> dict:
            idx = ready_index()
            toks = textproc.query_tokens(q)
            if group == "video":
                groups, more = idx.search_groups(q, f, k, offset, sort)
                out, n = [], 0
                for vid, hits in groups:
                    moments = []
                    for h in hits:
                        n += 1
                        moments.append(to_source(n, h, toks))
                    out.append({"video": idx.video_obj(vid), "moments": moments})
                return {"has_more": more, "groups": out}
            hits, more = idx.search_page(q, f, k, offset, sort)
            return {"has_more": more, "results": [to_source(offset + i + 1, h, toks) for i, h in enumerate(hits)]}

        body = await run_in_threadpool(do)
        if offset + k > MAX_OFFSET:
            # The next page would need offset > MAX_OFFSET, which is rejected.
            body["has_more"] = False
        took = int((time.monotonic() - t0) * 1000)
        log.info("search k=%d offset=%d sort=%s group=%s filtered=%s results=%d %dms",
                 k, offset, sort, group, f.active, len(body.get("results") or body.get("groups") or []), took)
        return {"q": q, "took_ms": took, **body}

    # ------------------------------------------------------------------ videos

    @app.get("/api/videos")
    async def videos(
        request: Request,
        channel: str = "all",
        date_from: str | None = Query(default=None, alias="from", max_length=10),
        date_to: str | None = Query(default=None, alias="to", max_length=10),
        q: str = "",
        sort: str = "newest",
        limit: int = 24,
        offset: int = 0,
    ):
        q = q.strip()
        if len(q) > MAX_TITLE_Q or sort not in ("newest", "oldest") or not (1 <= limit <= 50) or not (0 <= offset <= 100000):
            raise BadRequest("params")
        f = make_filters(channel, date_from, date_to)
        if (r := rate_limited(request, "videos", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        total, ids = await run_in_threadpool(app.state.catalog.list, f, q, sort, limit, offset)
        return {"total": total, "items": [idx.video_obj(v) for v in ids]}

    def known_video(video_id: str) -> bool:
        idx = ready_index()
        return bool(VIDEO_ID_RE.match(video_id)) and video_id in idx.videos

    @app.get("/api/videos/{video_id}")
    async def video_detail(request: Request, video_id: str):
        if (r := rate_limited(request, "videos", settings.rate_get_per_min)) is not None:
            return r
        if not known_video(video_id):
            return _err("not_found", 404)
        idx = ready_index()
        return {"video": idx.video_obj(video_id), "chunks": int(len(idx.video_chunks.get(video_id, [])))}

    @app.get("/api/videos/{video_id}/moments")
    async def video_moments(request: Request, video_id: str, q: str = "", k: int = 5):
        q = q.strip()
        if not (1 <= len(q) <= MAX_Q) or not (1 <= k <= 10):
            raise BadRequest("params")
        if (r := rate_limited(request, "search", settings.rate_search_per_min)) is not None:
            return r
        if not known_video(video_id):
            return _err("not_found", 404)

        def do() -> list[dict]:
            idx = ready_index()
            toks = textproc.query_tokens(q)
            return [to_source(n, h, toks) for n, h in enumerate(idx.moments(video_id, q, k), 1)]

        results = await run_in_threadpool(do)
        return {"video": ready_index().video_obj(video_id), "results": results}

    @app.get("/api/suggest")
    async def suggest(request: Request, q: str = ""):
        q = q.strip()
        if not (1 <= len(q) <= MAX_SUGGEST_Q):
            raise BadRequest("params")
        if (r := rate_limited(request, "suggest", settings.rate_suggest_per_min)) is not None:
            return r
        return {"q": q, "suggestions": await run_in_threadpool(app.state.catalog.suggest, q, 8)}

    # ------------------------------------------------------------------ answers

    @app.get("/api/answers/{answer_id}")
    async def answer(request: Request, answer_id: str):
        if (r := rate_limited(request, "answers", settings.rate_get_per_min)) is not None:
            return r
        st: AnswerStore | None = app.state.store
        rec = await run_in_threadpool(st.get, answer_id) if st is not None else None
        if rec is None:
            return _err("not_found", 404)
        return rec

    async def rewrite_query(q: str, history: list[dict]) -> tuple[str, bool]:
        llm = app.state.llm
        if not history or settings.rewrite_timeout <= 0 or not getattr(llm, "configured", False):
            return q, False
        async with llm_slot() as ok:
            if not ok:
                log.info("rewrite skipped: llm queue full")
                return q, False
            try:
                text = await llm.complete(rewrite_messages(q, history), max_tokens=80,
                                          timeout=settings.rewrite_timeout, temperature=0.0)
            except LLMError as e:
                log.info("rewrite skipped: %s", e)
                return q, False
        rq = _clean_rewrite(text)
        return (rq, True) if rq else (q, False)

    async def make_followups(q: str, answer: str, titles: list[str], lang: str) -> list[str]:
        llm = app.state.llm
        if not settings.followups_enabled or settings.followups_timeout <= 0 or not getattr(llm, "configured", False):
            return []
        async with llm_slot() as ok:
            if not ok:
                log.info("followups skipped: llm queue full")
                return []
            try:
                text = await llm.complete(followup_messages(q, answer, titles, lang), max_tokens=200,
                                          timeout=settings.followups_timeout, temperature=0.5)
            except LLMError as e:
                log.info("followups skipped: %s", e)
                return []
        return parse_followups(text, lang)

    def make_repair(lang: str):
        # Called only while the answer stream holds an LLM slot, at most
        # ScriptGuard.max_repairs times per answer, each with its own timeout.
        llm = app.state.llm
        if settings.repair_timeout <= 0:
            return None

        async def repair(word: str, context: str) -> str | None:
            text = await llm.complete(repair_messages(word, context, lang), max_tokens=40,
                                      timeout=settings.repair_timeout, temperature=0.0)
            line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            return line.strip('"\'`') or None

        return repair

    def save(rec: dict) -> None:
        st: AnswerStore | None = app.state.store
        if st is None:
            return
        try:
            st.put(rec)
        except Exception as e:  # noqa: BLE001 - sharing is best effort
            log.warning("answer store write failed: %s", type(e).__name__)

    def resolve_history(turns: list[HistoryTurn]) -> tuple[list[dict], bool]:
        """(history for the prompt, legacy). Turns given by answer_id are loaded from the
        store (unknown/expired ids are skipped); legacy {q, a} turns are used as sent."""
        st: AnswerStore | None = app.state.store
        out, legacy = [], False
        for t in turns:
            if t.answer_id:
                rec = st.get(t.answer_id) if st is not None else None
                if rec is not None:
                    out.append({"q": rec["q"], "a": rec["answer"]})
            elif t.q:
                legacy = True
                out.append({"q": t.q, "a": t.a or ""})
        return trim_history(out), legacy

    @app.post("/api/ask")
    async def ask(request: Request, body: AskBody):
        q = body.q.strip()
        if not q:
            raise BadRequest("q")
        f = make_filters(body.channel, body.date_from, body.date_to)
        if (r := ask_rate_limited(request)) is not None:
            return r
        lang = textproc.answer_language(q)
        turns = (body.history or [])[-10:]
        history, legacy = await run_in_threadpool(resolve_history, turns)
        # Answers built on client-sent (legacy) history are never stored: the client
        # could put arbitrary text in the "assistant" turn.
        persist = not legacy and app.state.store is not None
        cache_key = None if turns else (_norm_q(q), body.k, f)

        async def events() -> AsyncIterator[bytes]:
            t0 = time.monotonic()
            stage = "cache"
            cache: AnswerCache = app.state.cache
            try:
                rec = cache.get(cache_key) if cache_key is not None else None
                if rec is not None:
                    yield _sse("meta", {"answer_id": rec["answer_id"], "search_q": rec["search_q"]})
                    yield _sse("sources", {"sources": rec["sources"]})
                    for piece in _split_text(rec["answer"]):
                        yield _sse("token", {"t": piece})
                    if rec["followups"]:
                        yield _sse("followups", {"questions": rec["followups"]})
                    took = int((time.monotonic() - t0) * 1000)
                    yield _sse("done", {"answer_id": rec["answer_id"], "cached": True, "took_ms": took})
                    log.info("ask cached k=%d %dms", body.k, took)
                    return

                stage = "rewrite"
                search_q, rewritten = await rewrite_query(q, history)

                stage = "search"
                hits, sources = await run_in_threadpool(run_search, search_q, body.k, f)
                # Provisional id: done.answer_id is authoritative (null if not stored).
                answer_id = new_answer_id() if (persist and hits) else None
                yield _sse("meta", {"answer_id": answer_id, "search_q": search_q})
                yield _sse("sources", {"sources": sources})
                if not hits:
                    yield _sse("token", {"t": _msg("no_sources", lang)})
                    yield _sse("done", {"answer_id": None, "cached": False,
                                        "took_ms": int((time.monotonic() - t0) * 1000)})
                    return

                stage = "llm"
                first = None
                parts: list[str] = []
                allowed = q + "\n" + "\n".join(h.title + "\n" + h.text for h in hits)
                sg = ScriptGuard(allowed=allowed, repair=make_repair(lang),
                                 verbatim=VerbatimTracker([h.text for h in hits]))
                async with llm_slot() as ok:
                    if not ok:
                        log.warning("ask rejected: llm queue full")
                        yield _sse("error", {"code": "llm_unavailable", "message": _msg("busy", lang)})
                        return
                    async for piece in app.state.llm.stream(build_messages(q, hits, lang, history)):
                        out = await sg.feed(piece)
                        if out:
                            if first is None:
                                first = time.monotonic() - t0
                            parts.append(out)
                            yield _sse("token", {"t": out})
                    out = await sg.flush()
                    if out:
                        parts.append(out)
                        yield _sse("token", {"t": out})
                answer = "".join(parts).strip()
                if sg.verbatim_cut:
                    answer_id = None  # copied a transcript at length: never stored or cached

                stage = "followups"
                titles = list(dict.fromkeys(h.title for h in hits))
                followups = await make_followups(q, answer, titles, lang) if answer else []
                if followups:
                    yield _sse("followups", {"questions": followups})

                stage = "store"
                rec = {
                    "answer_id": answer_id, "created_ts": time.time(), "q": q, "search_q": search_q,
                    "channel": body.channel, "from": body.date_from or None, "to": body.date_to or None,
                    "sources": sources, "answer": answer, "followups": followups,
                }
                if answer_id and answer:
                    await run_in_threadpool(save, rec)
                if cache_key is not None and answer and not sg.verbatim_cut and not legacy:
                    cache.put(cache_key, rec)
                took = int((time.monotonic() - t0) * 1000)
                yield _sse("done", {"answer_id": answer_id if answer else None, "cached": False, "took_ms": took})
                log.info(
                    "ask k=%d sources=%d history=%d legacy=%s rewritten=%s first_token=%.2fs total=%.2fs "
                    "guard=%d/%d/%d verbatim_cut=%s followups=%d",
                    body.k, len(sources), len(history), legacy, rewritten, first or -1, took / 1000,
                    sg.detected, sg.repaired, sg.stripped, sg.verbatim_cut, len(followups),
                )
            except LLMError as e:
                log.warning("ask failed at %s: %s", stage, e)
                yield _sse("error", {"code": "llm_unavailable", "message": _msg("failed", lang)})
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("ask failed at %s", stage)
                yield _sse("error", {"code": "internal", "message": _msg("failed", lang)})

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    return app


def main_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
