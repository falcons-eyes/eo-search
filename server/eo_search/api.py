"""HTTP API (see docs/API.md)."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import time
from collections import deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import textproc
from .config import Settings, get_settings
from .index import SearchIndex, to_source
from .llm import LLMClient, LLMError, build_messages

log = logging.getLogger("eo_search")

MAX_Q = 500
MAX_K = 12
MAX_BODY = 4096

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


class RateLimiter:
    """Sliding-window limiter per (bucket, ip). In-memory, single process."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = {}
        self._last_prune = time.monotonic()

    def allow(self, bucket: str, ip: str, limit: int, window: float = 60.0) -> bool:
        now = time.monotonic()
        if now - self._last_prune > 300:
            self._prune(now, window)
        q = self._hits.setdefault((bucket, ip), deque())
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def _prune(self, now: float, window: float) -> None:
        stale = [key for key, q in self._hits.items() if not q or now - q[-1] > window]
        for key in stale:
            del self._hits[key]
        self._last_prune = now


class AskBody(BaseModel):
    q: str = Field(min_length=1, max_length=MAX_Q)
    k: int = Field(default=8, ge=1, le=MAX_K)
    channel: Channel = "all"


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


def create_app(settings: Settings | None = None, index: SearchIndex | None = None, llm: LLMClient | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.index is None:
            from .embed import Embedder

            t0 = time.monotonic()
            embedder = Embedder(settings.embed_model, settings.embed_max_len, settings.embed_threads)
            idx = SearchIndex(settings.index_dir, embedder)
            if idx.meta.get("embed_model") not in (None, settings.embed_model):
                raise RuntimeError("index was built with a different embedding model")
            # Warm up the tokenizer and the model so the first request is not slow.
            await run_in_threadpool(idx.search, "warm up 워밍업", 1, "all")
            idx._qcache.clear()
            app.state.index = idx
            log.info("index loaded: %d videos, %d chunks in %.1fs", idx.n_videos, idx.n_chunks, time.monotonic() - t0)
        if app.state.llm is None:
            app.state.llm = LLMClient(settings)
        try:
            yield
        finally:
            await app.state.llm.aclose()

    app = FastAPI(
        title="eo-search",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.index = index
    app.state.llm = llm
    app.state.limiter = RateLimiter()
    app.state.llm_sem = asyncio.Semaphore(max(1, settings.llm_concurrency))

    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type"],
            allow_credentials=False,
            max_age=600,
        )

    @app.middleware("http")
    async def guard(request: Request, call_next):
        cl = request.headers.get("content-length")
        if cl is None and request.method in ("POST", "PUT", "PATCH"):
            # Chunked bodies would bypass the size cap; browsers always send Content-Length,
            # and the HTTP server rejects bodies longer than the declared length.
            return JSONResponse({"error": "length_required"}, status_code=411)
        if cl is not None:
            try:
                too_big = int(cl) > MAX_BODY
            except ValueError:
                too_big = True
            if too_big:
                return JSONResponse({"error": "payload_too_large"}, status_code=413)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    @app.exception_handler(RequestValidationError)
    async def on_validation(request: Request, exc: RequestValidationError):
        return JSONResponse({"error": "invalid_request"}, status_code=400)

    @app.exception_handler(StarletteHTTPException)
    async def on_http(request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "error")
        return JSONResponse({"error": code}, status_code=exc.status_code)

    @app.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception):
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"error": "internal_error"}, status_code=500)

    def client_ip(request: Request) -> str:
        if settings.trust_cf_header:
            cf = request.headers.get("cf-connecting-ip", "").strip()
            if cf:
                try:
                    return str(ipaddress.ip_address(cf))
                except ValueError:
                    pass
        return request.client.host if request.client else "unknown"

    def rate_limited(request: Request, bucket: str, limit: int) -> JSONResponse | None:
        if not app.state.limiter.allow(bucket, client_ip(request), limit):
            return JSONResponse({"error": "rate_limited"}, status_code=429, headers={"Retry-After": "60"})
        return None

    def run_search(q: str, k: int, channel: str) -> tuple[list, list[dict]]:
        idx: SearchIndex = app.state.index
        hits = idx.search(q, k=k, channel=channel)
        toks = textproc.query_tokens(q)
        return hits, [to_source(n, h, toks) for n, h in enumerate(hits, 1)]

    @app.get("/api/health")
    async def health():
        idx = app.state.index
        if idx is None:
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True, "videos": idx.n_videos, "chunks": idx.n_chunks}

    @app.get("/api/search")
    async def search(request: Request, q: str = "", k: int = 10, channel: str = "all"):
        q = q.strip()
        if not (1 <= len(q) <= MAX_Q) or not (1 <= k <= MAX_K) or channel not in ("all", "ko", "en"):
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if (r := rate_limited(request, "search", settings.rate_search_per_min)) is not None:
            return r
        t0 = time.monotonic()
        _, sources = await run_in_threadpool(run_search, q, k, channel)
        log.info("search k=%d channel=%s results=%d %.0fms", k, channel, len(sources), (time.monotonic() - t0) * 1000)
        return {"q": q, "results": sources}

    @app.post("/api/ask")
    async def ask(request: Request, body: AskBody):
        q = body.q.strip()
        if not q:
            return JSONResponse({"error": "invalid_request"}, status_code=400)
        if (r := rate_limited(request, "ask", settings.rate_ask_per_min)) is not None:
            return r
        lang = textproc.answer_language(q)

        async def events() -> AsyncIterator[bytes]:
            t0 = time.monotonic()
            stage = "search"
            try:
                hits, sources = await run_in_threadpool(run_search, q, body.k, body.channel)
                yield _sse("sources", {"sources": sources})
                if not hits:
                    yield _sse("token", {"t": _msg("no_sources", lang)})
                    yield _sse("done", {})
                    return
                stage = "queue"
                try:
                    await asyncio.wait_for(app.state.llm_sem.acquire(), timeout=settings.llm_queue_timeout)
                except asyncio.TimeoutError:
                    log.warning("ask rejected: llm queue full")
                    yield _sse("error", {"message": _msg("busy", lang)})
                    return
                stage = "llm"
                first = None
                try:
                    async for piece in app.state.llm.stream(build_messages(q, hits, lang)):
                        if first is None:
                            first = time.monotonic() - t0
                        yield _sse("token", {"t": piece})
                finally:
                    app.state.llm_sem.release()
                yield _sse("done", {})
                log.info(
                    "ask k=%d sources=%d first_token=%.2fs total=%.2fs",
                    body.k, len(sources), first or -1, time.monotonic() - t0,
                )
            except LLMError as e:
                log.warning("ask failed at %s: %s", stage, e)
                yield _sse("error", {"message": _msg("failed", lang)})
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("ask failed at %s", stage)
                yield _sse("error", {"message": _msg("failed", lang)})

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    return app


def main_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
