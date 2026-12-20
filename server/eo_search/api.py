"""HTTP API (see docs/API.md)."""

from __future__ import annotations

import asyncio
import importlib
import inspect
import ipaddress
import json
import logging
import math
import re
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing, asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from fastapi import FastAPI, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import ClientDisconnect

from . import textproc
from .catalog import Catalog
from .config import Settings, get_settings
from .guard import ScriptGuard, VerbatimTracker, has_foreign
from .index import POOL, VIDEO_ID_RE, Filters, Hit, SearchIndex, parse_date_bound, to_source
from .llm import (
    LLMClient,
    LLMError,
    build_messages,
    clean_model_text,
    expand_query,
    expansion_messages,
    followup_messages,
    parse_expansion,
    parse_followups,
    repair_messages,
    rewrite_messages,
    trim_history,
)
from .personas import GENERIC_DISCLAIMER, PERSONA_ID_RE, Persona, PersonaRegistry
from .personas import KINDS as PERSONA_KINDS
from .personas import SORTS as PERSONA_SORTS
from .resilience import Busy, SlotGate
from .store import OWNER_KEY_RE, AnswerCache, AnswerStore, iso, new_answer_id, owner_hash, same_owner
from .verify import answer_verifier
from .viz import MAX_HEAT_VIDEOS, MAX_MOMENTS, PERIOD_RE, TERMS_BY_ID, Insights, PeopleMap, Trends, heat

log = logging.getLogger("eo_search")
access_log = logging.getLogger("eo_search.access")
# httpx logs every request URL at INFO; keep upstream details out of the logs.
logging.getLogger("httpx").setLevel(logging.WARNING)

MAX_Q = 500
MAX_K_ASK = 12
MAX_K_SEARCH = 30
# v3: pages are slices of a POOL-sized candidate list (index.POOL = 200).
MAX_OFFSET = POOL - 10          # 190
MAX_GROUP_OFFSET = 90
MAX_SHARE_BODY = 1024  # POST /api/threads
READY_TTL = 2.0  # seconds between real index/store probes for /api/ready
MAX_VIDEOS_LIMIT = 60
MAX_SUGGEST_Q = 50
MAX_TITLE_Q = 100
MAX_PERSONAS_LIMIT = 60
# Persona answers with these verifier flags are shown but never stored or cached (no
# permalink with invented figures in a real person's mouth). Added to the prompt module's
# PERSONA_BLOCKING / PERSONA_NO_CACHE / PERSONA_NO_STORE sets.
PERSONA_NO_STORE_FLAGS = frozenset({"new_number", "verifier_error"})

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

# Request id of the request being handled (set by RequestContext, read by _err and logs).
_RID: ContextVar[str] = ContextVar("eo_request_id", default="-")


def _msg(key: str, lang: str) -> str:
    return MESSAGES[key]["ko" if lang == "ko" else "en"]


class IndexNotReady(Exception):
    """The search index is not loaded yet (or any more): 503 `unavailable`."""


class InFlight:
    """Requests in progress per client key, for a fair share of the shared capacity.
    Event loop only. The map holds only keys with something in progress."""

    def __init__(self, cap: int):
        self.cap = cap
        self._n: dict[str, int] = {}

    def count(self, key: str) -> int:
        return self._n.get(key, 0)

    def try_enter(self, key: str) -> Callable[[], None] | None:
        """A release function (idempotent), or None when `key` is at its cap."""
        if self.cap <= 0:
            return lambda: None
        n = self._n.get(key, 0)
        if n >= self.cap:
            return None
        self._n[key] = n + 1
        done = False

        def leave() -> None:
            nonlocal done
            if done:
                return
            done = True
            m = self._n.get(key, 0) - 1
            if m > 0:
                self._n[key] = m
            else:
                self._n.pop(key, None)

        return leave


class BadRequest(Exception):
    pass


def _err(code: str, status: int, headers: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": code, "request_id": _RID.get()}, status_code=status, headers=headers)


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


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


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
    # Random per-browser key (22-64 URL-safe chars). Only its hash is stored; it lets the
    # browser share its own conversations as threads (POST /api/threads).
    owner_key: str | None = Field(default=None, pattern=OWNER_KEY_RE.pattern)


class PersonaAskBody(BaseModel):
    """POST /api/personas/{id}/ask: the /api/ask body without filters (extra keys such as
    channel/from/to are ignored; the persona's own videos are the filter)."""

    q: str = Field(min_length=1, max_length=MAX_Q)
    k: int | None = Field(default=None, ge=1, le=MAX_K_ASK)
    history: list[HistoryTurn] | None = Field(default=None, max_length=10)
    owner_key: str | None = Field(default=None, pattern=OWNER_KEY_RE.pattern)


@dataclass
class AskPlan:
    """What one answer request asks for, after validation (shared by /api/ask and the
    persona ask). Persona asks set `persona`; the rest of the pipeline is the same."""

    q: str
    k: int
    filters: Filters
    turns: list[HistoryTurn]
    owner_key: str | None
    channel: str = "all"
    date_from: str | None = None
    date_to: str | None = None
    persona: Persona | None = None
    prompts: Any = None  # the persona_prompts module (persona asks only)
    max_per_video: int = 2
    rate_checked: bool = False  # the endpoint already charged the ask rate limit


@dataclass
class AnswerDraft:
    """A finished answer, before follow-ups, storing and caching.

    Verifiers (create_app(verifiers=[...]) or app.state.verifiers) receive it after the
    answer stream ends. A verifier may set `persist = False` (not stored, not cached;
    `done.answer_id` is null), add entries to `flags` (logged), or append SSE events
    `(name, data)` to `events`, which are sent before `followups`, or set `followups = False`
    to skip follow-up questions. A verifier that raises
    is logged and makes the answer non-persistent; the client still gets `done`.
    """

    q: str
    search_q: str
    lang: str
    answer: str
    hits: list[Hit]
    sources: list[dict]
    history: list[dict]
    verbatim_cut: bool = False
    persist: bool = True
    followups: bool = True
    flags: dict[str, Any] = field(default_factory=dict)
    events: list[tuple[str, dict]] = field(default_factory=list)
    # Persona asks ("CEO와 대화"): the persona's internal profile (incl. style guidance); None otherwise.
    persona: dict | None = None


Verifier = Callable[[AnswerDraft], "Awaitable[None] | None"]


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode("utf-8")


PING = b": ping\n\n"


class SSEResponse(StreamingResponse):
    """Server-sent events with keep-alive pings and prompt cleanup on disconnect.

    The event generator runs in its own task. The response task forwards its chunks,
    sends `: ping` after `ping_interval` idle seconds, and watches `receive()` for
    `http.disconnect`. On disconnect (or a failed send) the generator task is cancelled,
    so its `finally`/`async with` blocks run at once: the upstream LLM stream is closed
    and the LLM slot released.
    """

    def __init__(self, content: AsyncIterator[bytes], ping_interval: float = 10.0,
                 headers: dict | None = None, on_close: Callable[[], None] | None = None):
        super().__init__(content, media_type="text/event-stream", headers=headers)
        self.ping_interval = max(0.01, ping_interval)
        self.on_close = on_close

    async def __call__(self, scope, receive, send) -> None:
        queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=32)
        gen = self.body_iterator

        async def produce() -> None:
            async with aclosing(gen) as events:
                async for chunk in events:
                    await queue.put(chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8"))

        async def watch() -> None:
            while True:
                msg = await receive()
                if msg["type"] == "http.disconnect":
                    return

        producer: asyncio.Task | None = None
        watcher: asyncio.Task | None = None
        getter: asyncio.Future | None = None
        disconnected = False
        try:
            # Inside the try: if even the first send fails, on_close still runs (it frees
            # the caller's admission reservation) and the generator is closed.
            await send({"type": "http.response.start", "status": self.status_code, "headers": self.raw_headers})
            producer = asyncio.create_task(produce())
            watcher = asyncio.create_task(watch())
            while True:
                if getter is None:
                    getter = asyncio.ensure_future(queue.get())
                done, _ = await asyncio.wait({getter, producer, watcher}, timeout=self.ping_interval,
                                             return_when=asyncio.FIRST_COMPLETED)
                if getter in done:
                    chunk = getter.result()
                    getter = None
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                elif watcher in done:
                    disconnected = True
                    break
                elif producer in done:
                    if queue.empty():
                        break
                else:
                    await send({"type": "http.response.body", "body": PING, "more_body": True})
            if not disconnected:
                await send({"type": "http.response.body", "body": b"", "more_body": False})
        except (OSError, ClientDisconnect):  # the socket went away mid-send
            disconnected = True
        finally:
            tasks = [t for t in (getter, watcher, producer) if t is not None]
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if producer is None and hasattr(gen, "aclose"):
                await gen.aclose()  # never started: nothing to clean up inside, but close it
            if self.on_close is not None:
                self.on_close()
        if producer is not None and producer.done() and not producer.cancelled() and producer.exception() is not None:
            log.error("event stream failed: %s", type(producer.exception()).__name__)


class RequestContext:
    """Outermost middleware: request id, common headers, one access-log line per request.

    The access line has the request id, method, route template (never the query string),
    status, latency and a few counters the endpoints add (cache hit, LLM first-token time,
    queue wait). Client IPs, questions and upstream details are never logged.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        rid = secrets.token_hex(8)
        _RID.set(rid)
        scope["eo.rid"] = rid
        stats: dict = scope.setdefault("eo.log", {})
        t0 = time.monotonic()
        status = 0

        async def send_with_headers(msg) -> None:
            nonlocal status
            if msg["type"] == "http.response.start":
                status = msg["status"]
                msg["headers"] = list(msg.get("headers") or [])
                h = MutableHeaders(scope=msg)
                h["X-Request-Id"] = rid
                if "x-content-type-options" not in h:
                    h["X-Content-Type-Options"] = "nosniff"
                if "referrer-policy" not in h:
                    h["Referrer-Policy"] = "no-referrer"
            await send(msg)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception:
            log.exception("unhandled error rid=%s", rid)
            if not status:
                await _err("internal", 500)(scope, receive, send_with_headers)
        finally:
            route = getattr(scope.get("route"), "path", None) or "-"
            extra = "".join(f" {k}={v}" for k, v in stats.items())
            access_log.info("rid=%s %s %s status=%d ms=%d%s", rid, scope.get("method", "-"), route, status,
                            int((time.monotonic() - t0) * 1000), extra)


class BodyGuard:
    """Inner middleware (inside CORS): POST body limits and a JSON 500 for any
    unhandled error, so that error responses still carry CORS headers."""

    def __init__(self, app, max_body: int):
        self.app = app
        self.max_body = max_body

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers") or []}
        cl = headers.get(b"content-length")
        if cl is None and scope.get("method") in ("POST", "PUT", "PATCH"):
            # Chunked bodies would bypass the size cap; browsers always send Content-Length,
            # and the HTTP server rejects bodies longer than the declared length.
            await _err("length_required", 411)(scope, receive, send)
            return
        if cl is not None:
            try:
                too_big = int(cl) > self.max_body
            except ValueError:
                too_big = True
            if too_big:
                await _err("payload_too_large", 413)(scope, receive, send)
                return
        started = False

        async def tracked(msg) -> None:
            nonlocal started
            if msg["type"] == "http.response.start":
                started = True
            await send(msg)

        try:
            await self.app(scope, receive, tracked)
        except Exception:
            log.exception("unhandled error on %s", getattr(scope.get("route"), "path", "-"))
            if not started:
                await _err("internal", 500)(scope, receive, send)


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


def page_info(total: int, offset: int, size: int, max_offset: int | None = None, capped: bool = False) -> dict:
    """v3 pagination block. has_more is false when the next page's offset would be rejected."""
    nxt = offset + size
    more = total > nxt and (max_offset is None or nxt <= max_offset)
    return {"total": total, "total_capped": capped, "offset": offset,
            "next_offset": nxt if more else None, "has_more": more}


def _norm_q(q: str) -> str:
    return " ".join(textproc.normalize(q).split()).lower()


def _split_text(text: str, parts: int = 4) -> list[str]:
    if not text:
        return []
    size = max(1, math.ceil(len(text) / parts))
    return [text[i:i + size] for i in range(0, len(text), size)]


def _clean_rewrite(text: str) -> str:
    text = clean_model_text(text or "")
    line = next((" ".join(ln.split()) for ln in text.splitlines() if ln.strip()), "")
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
    verifiers: list[Verifier] | None = None,
    personas: PersonaRegistry | None = None,
    persona_prompts: Any = None,
    people_map: PeopleMap | None = None,
    insights: Insights | None = None,
) -> FastAPI:
    """`verifiers` defaults to [verify.answer_verifier]; pass [] to run none.
    `personas` defaults to the registry in settings.persona_dir (empty if missing);
    `persona_prompts` defaults to the eo_search.persona_prompts module (imported lazily)."""
    settings = settings or get_settings()

    def load_personas(idx: SearchIndex) -> PersonaRegistry:
        try:
            dates = {vid: v.get("upload_date") or None for vid, v in idx.videos.items()}
            return PersonaRegistry.load(settings.persona_dir, dates)
        except Exception as e:  # noqa: BLE001 - personas are optional; search must start
            log.warning("personas disabled: %s", type(e).__name__)
            return PersonaRegistry()

    async def warm_trends() -> None:
        try:
            idx = app.state.index
            if idx is not None:
                await run_in_threadpool(trends_for, idx)
        except Exception as e:  # noqa: BLE001 - built again on first use
            log.warning("trends warm-up failed: %s", type(e).__name__)

    async def purge_loop() -> None:
        while True:
            await asyncio.sleep(max(1.0, settings.store_purge_interval))
            st: AnswerStore | None = app.state.store
            if st is None:
                continue
            try:
                n = await run_in_threadpool(st.purge)
                if n:
                    log.info("answer store purge: %d expired rows deleted", n)
            except Exception as e:  # noqa: BLE001 - try again next round
                log.warning("answer store purge failed: %s", type(e).__name__)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if app.state.index is None:
            t0 = time.monotonic()
            try:
                from .embed import Embedder

                embedder = Embedder(settings.embed_model, settings.embed_max_len, settings.embed_threads)
            except Exception as e:  # noqa: BLE001 - full-text search still works without it
                log.error("embedding model failed to load (%s); full-text search only", type(e).__name__)
                embedder = None
            reranker = None
            if settings.rerank and embedder is not None:
                try:
                    from .rerank import Reranker

                    reranker = Reranker(settings.rerank_model, settings.rerank_max_len, settings.embed_threads)
                except Exception as e:  # noqa: BLE001
                    log.error("reranker failed to load (%s); rerank off", type(e).__name__)
            idx = SearchIndex(settings.index_dir, embedder, reranker=reranker, rerank_top_n=settings.rerank_top_n)
            if idx.meta.get("embed_model") not in (None, settings.embed_model):
                raise RuntimeError("index was built with a different embedding model")
            # Warm up the tokenizer and the models so the first request is not slow.
            await run_in_threadpool(idx.search, "warm up 워밍업", 1, "all")
            idx.clear_caches()
            app.state.index = idx
            log.info("index loaded: %d videos, %d chunks, dense=%s rerank=%s in %.1fs",
                     idx.n_videos, idx.n_chunks, embedder is not None, idx.rerank_enabled, time.monotonic() - t0)
        if app.state.catalog is None:
            app.state.catalog = await run_in_threadpool(Catalog, app.state.index.videos)
        if app.state.channel_stats is None:
            app.state.channel_stats = app.state.index.channel_stats()
        if app.state.personas is None:
            app.state.personas = await run_in_threadpool(load_personas, app.state.index)
        if app.state.people_map is None:
            app.state.people_map = await run_in_threadpool(PeopleMap.load, settings.persona_dir)
        if app.state.insights is None:
            app.state.insights = await run_in_threadpool(Insights.load, settings.persona_dir)
        if app.state.store is None and settings.state_dir:
            try:
                app.state.store = await run_in_threadpool(
                    AnswerStore, settings.state_dir, settings.share_days, settings.share_max_rows)
            except Exception as e:  # noqa: BLE001 - sharing is optional
                log.warning("answer store disabled: %s", type(e).__name__)
        if app.state.llm is None:
            app.state.llm = LLMClient(settings)
        purger = asyncio.create_task(purge_loop()) if settings.store_purge_interval > 0 else None
        # Trends take a few seconds to count; do it now so the first visitor does not wait.
        warm = asyncio.create_task(warm_trends())
        try:
            yield
        finally:
            if purger is not None:
                purger.cancel()
                await asyncio.gather(purger, return_exceptions=True)
            warm.cancel()
            await asyncio.gather(warm, return_exceptions=True)
            try:
                await app.state.llm.aclose()
            except Exception as e:  # noqa: BLE001
                log.warning("llm client close failed: %s", type(e).__name__)
            if app.state.store is not None:
                app.state.store.close()
            if app.state.index is not None and hasattr(app.state.index, "close"):
                app.state.index.close()
            log.info("shutdown complete")

    app = FastAPI(title="eo-search", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.index = index
    app.state.catalog = Catalog(index.videos) if index is not None else None
    app.state.channel_stats = index.channel_stats() if index is not None else None
    app.state.llm = llm
    app.state.store = store
    app.state.personas = personas if personas is not None else (load_personas(index) if index is not None else None)
    app.state.persona_prompts = persona_prompts
    app.state.people_map = people_map if people_map is not None else (
        PeopleMap.load(settings.persona_dir) if index is not None else None)
    app.state.insights = insights if insights is not None else (
        Insights.load(settings.persona_dir) if index is not None else None)
    app.state.trends = None  # (index, Trends), built on first use
    app.state.cache = AnswerCache(settings.answer_cache_ttl, settings.answer_cache_size)
    app.state.limiter = RateLimiter(settings.rate_max_keys)
    app.state.llm_gate = SlotGate(settings.llm_concurrency, settings.llm_max_queue, settings.llm_queue_timeout, "llm",
                                  initial_hold=settings.llm_expected_answer_seconds)
    app.state.search_gate = SlotGate(settings.search_concurrency, settings.search_max_queue,
                                     settings.search_queue_timeout, "search")
    app.state.verifiers = list(verifiers if verifiers is not None else [answer_verifier])
    app.state.ask_inflight = InFlight(settings.ask_max_inflight_per_client)
    app.state.search_inflight = InFlight(settings.search_max_inflight_per_client)
    proxy_trusted = _proxy_matcher(settings.trusted_proxies)

    # Order (outermost first): RequestContext -> CORS -> BodyGuard -> routes.
    app.add_middleware(BodyGuard, max_body=settings.max_body)
    if settings.allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.allowed_origins),
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type"],
            expose_headers=["Retry-After", "X-Request-Id"],
            allow_credentials=False,
            max_age=600,
        )
    app.add_middleware(RequestContext)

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

    @app.exception_handler(IndexNotReady)
    async def on_not_ready(request: Request, exc: IndexNotReady):
        return _err("unavailable", 503, {"Retry-After": "10"})

    @app.exception_handler(Exception)
    async def on_error(request: Request, exc: Exception):
        # Route template only: concrete paths carry answer ids (share capabilities).
        log.exception("unhandled error on %s", getattr(request.scope.get("route"), "path", "-"))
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

    def ask_global_limited() -> JSONResponse | None:
        """The all-clients ceiling. Charged only for asks that will actually run, so that
        refused (busy / over-share) requests cannot drain it."""
        wait = app.state.limiter.check("ask-global", "*", settings.rate_ask_global_per_min)
        if wait:
            return _err("rate_limited", 429, {"Retry-After": str(wait)})
        return None

    def over_share(request: Request) -> JSONResponse:
        stats_of(request)["inflight"] = 1
        return _err("rate_limited", 429, {"Retry-After": "3"})

    def stats_of(request: Request) -> dict:
        return request.scope.setdefault("eo.log", {})

    def busy_response(b: Busy, request: Request) -> JSONResponse:
        stats_of(request)["busy"] = 1
        return _err("busy", 503, {"Retry-After": str(b.retry_after)})

    def ready_index() -> SearchIndex:
        idx = app.state.index
        if idx is None:
            raise IndexNotReady()
        return idx

    async def in_search_slot(fn: Callable, *args):
        """Run blocking search work in a worker thread, at most SEARCH_CONCURRENCY at once."""
        async with app.state.search_gate.slot():
            return await run_in_threadpool(fn, *args)

    async def search_work(request: Request, fn: Callable) -> tuple[Any, JSONResponse | None]:
        """(result, None), or (None, error response) when the client is over its share of
        searches in progress (429) or the search queue is full (503)."""
        leave = app.state.search_inflight.try_enter(client_key(client_ip(request)))
        if leave is None:
            return None, over_share(request)
        try:
            return await in_search_slot(fn), None
        except Busy as b:
            return None, busy_response(b, request)
        finally:
            leave()

    def run_search(q: str, k: int, f: Filters, max_per_video: int = 2) -> tuple[list, list[dict], bool]:
        """(hits, sources, degraded)."""
        idx = ready_index()
        info = getattr(idx, "search_info", None)
        kw = {"max_per_video": max_per_video} if max_per_video != 2 else {}
        hits, degraded = (info(q, k=k, filters=f, **kw) if info is not None
                          else (idx.search(q, k=k, filters=f, **kw), False))
        toks = textproc.query_tokens(q)
        return hits, [to_source(n, h, toks) for n, h in enumerate(hits, 1)], degraded

    def llm_available(llm) -> bool:
        fn = getattr(llm, "available", None)
        return fn() if fn is not None else bool(getattr(llm, "configured", False))

    def llm_health() -> str:
        """ok | down only (down: not configured or breaker open). Queue load is never shown."""
        llm = app.state.llm
        return "ok" if llm is not None and llm_available(llm) else "down"

    # /api/ready probes the index and the store at most once per READY_TTL seconds (one
    # worker-thread hop, single flight); other calls answer from the last result.
    ready_state: dict = {"at": None, "ref": None, "index": False, "store": False}
    ready_lock = asyncio.Lock()

    async def probe_ready() -> None:
        idx, st = app.state.index, app.state.store
        ref = (id(idx), id(st))

        def fresh() -> bool:
            return (ready_state["at"] is not None and ready_state["ref"] == ref
                    and time.monotonic() - ready_state["at"] < READY_TTL)

        if fresh() or (ready_lock.locked() and ready_state["ref"] == ref):
            return
        async with ready_lock:
            if fresh():
                return

            def check() -> tuple[bool, bool]:
                index_ok = idx is not None and bool(getattr(idx, "ping", lambda: True)())
                store_ok = st is not None and bool(st.ping())
                return index_ok, store_ok

            index_ok, store_ok = await run_in_threadpool(check)
            ready_state.update(at=time.monotonic(), ref=ref, index=index_ok, store=store_ok)

    # ------------------------------------------------------------------ info

    @app.get("/api/health")
    async def health():
        idx = app.state.index
        if idx is None:
            return JSONResponse({"ok": False}, status_code=503)
        return {"ok": True, "videos": idx.n_videos, "chunks": idx.n_chunks}

    @app.get("/api/ready")
    async def ready(request: Request):
        # The container healthcheck calls from loopback and is never limited.
        if not _is_loopback(request.client.host if request.client else ""):
            if (r := rate_limited(request, "ready", settings.rate_ready_per_min)) is not None:
                return r
        await probe_ready()
        idx = app.state.index
        index_ok, store_ok = ready_state["index"], ready_state["store"]
        ok = bool(index_ok and (store_ok or not settings.state_dir))
        body = {"ok": ok, "index": bool(index_ok), "store": bool(store_ok), "llm": llm_health(),
                "search": "ok" if idx is None or getattr(idx, "dense_ok", True) else "degraded"}
        return JSONResponse(body, status_code=200 if ok else 503)

    @app.get("/api/meta")
    async def meta(request: Request):
        if (r := rate_limited(request, "meta", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        built = idx.meta.get("built_at")
        llm_ok = bool(getattr(app.state.llm, "configured", False))
        body = {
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
        n_personas = len(personas_reg())
        if n_personas:
            body["personas"] = {"count": n_personas}
        has_ins = bool(n_personas and app.state.insights is not None)
        body["viz"] = {"trends": True, "map": bool(n_personas and app.state.people_map is not None), "heat": True,
                       "debates": has_ins, "journeys": has_ins, "network": has_ins}
        return body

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
        if sort not in ("relevance", "newest", "oldest") or group not in ("none", "video"):
            raise BadRequest("params")
        max_offset = MAX_GROUP_OFFSET if group == "video" else MAX_OFFSET
        if not (1 <= len(q) <= MAX_Q) or not (1 <= k <= MAX_K_SEARCH) or not (0 <= offset <= max_offset):
            raise BadRequest("params")
        f = make_filters(channel, date_from, date_to)
        if (r := rate_limited(request, "search", settings.rate_search_per_min)) is not None:
            return r
        t0 = time.monotonic()

        def do() -> dict:
            idx = ready_index()
            toks = textproc.query_tokens(q)
            if group == "video":
                groups, total, capped = idx.group_page(q, f, k, offset, sort)
                out, n = [], 0
                for vid, hits in groups:
                    moments = []
                    for h in hits:
                        n += 1
                        moments.append(to_source(n, h, toks))
                    out.append({"video": idx.video_obj(vid), "moments": moments})
                return {**page_info(total, offset, k, max_offset, capped), "groups": out}
            hits, total, capped = idx.page(q, f, k, offset, sort)
            return {**page_info(total, offset, k, max_offset, capped),
                    "results": [to_source(offset + i + 1, h, toks) for i, h in enumerate(hits)]}

        body, err = await search_work(request, do)
        if err is not None:
            return err
        took = int((time.monotonic() - t0) * 1000)
        st = stats_of(request)
        st.update(k=k, offset=offset, group=group, n=len(body.get("results") or body.get("groups") or []))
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
        if (len(q) > MAX_TITLE_Q or sort not in ("newest", "oldest") or not (1 <= limit <= MAX_VIDEOS_LIMIT)
                or not (0 <= offset <= 100000)):
            raise BadRequest("params")
        f = make_filters(channel, date_from, date_to)
        if (r := rate_limited(request, "videos", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        total, ids = await run_in_threadpool(app.state.catalog.list, f, q, sort, limit, offset)
        return {**page_info(total, offset, limit), "items": [idx.video_obj(v) for v in ids]}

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

        results, err = await search_work(request, do)
        if err is not None:
            return err
        return {"video": ready_index().video_obj(video_id), "results": results}

    @app.get("/api/suggest")
    async def suggest(request: Request, q: str = ""):
        q = q.strip()
        if not (1 <= len(q) <= MAX_SUGGEST_Q):
            raise BadRequest("params")
        if (r := rate_limited(request, "suggest", settings.rate_suggest_per_min)) is not None:
            return r
        return {"q": q, "suggestions": await run_in_threadpool(app.state.catalog.suggest, q, 8)}

    # ------------------------------------------------------------------ personas

    def personas_reg() -> PersonaRegistry:
        reg = app.state.personas
        return reg if reg is not None else PersonaRegistry()

    def with_persona(rec: dict) -> dict:
        """Persona answers carry persona_id and the persona's card (null when it is no longer
        published); normal answers keep their v3 shape (no persona keys)."""
        pid = rec.get("persona_id")
        if not pid:
            rec.pop("persona_id", None)
            return rec
        p = personas_reg().get(pid)
        rec["persona"] = p.card() if p is not None else None
        # Rule 3: wherever a persona answer is served, it says it is a reconstruction.
        rec["disclaimer"] = p.disclaimer() if p is not None else dict(GENERIC_DISCLAIMER)
        return rec

    def persona_prompts_module():
        """The prompt module, or None while it is not installed (persona asks → 503)."""
        mod = app.state.persona_prompts
        if mod is None:
            try:
                mod = importlib.import_module(".persona_prompts", __package__)
            except ImportError:
                log.warning("persona prompts unavailable")
                return None
            app.state.persona_prompts = mod
        return mod

    @app.get("/api/personas")
    async def personas_list(
        request: Request,
        q: str = "",
        kind: str = "all",
        channel: str = "all",
        sort: str = "featured",
        limit: int = 24,
        offset: int = 0,
    ):
        q = q.strip()
        if (len(q) > MAX_TITLE_Q or kind not in ("all", *PERSONA_KINDS) or channel not in ("all", "ko", "en")
                or sort not in PERSONA_SORTS or not (1 <= limit <= MAX_PERSONAS_LIMIT) or not (0 <= offset <= 100000)):
            raise BadRequest("params")
        if (r := rate_limited(request, "personas", settings.rate_get_per_min)) is not None:
            return r
        total, page = personas_reg().search(q, kind, channel, sort, limit, offset)
        return {**page_info(total, offset, limit), "personas": [p.card() for p in page]}

    @app.get("/api/personas/{persona_id}")
    async def persona_detail(request: Request, persona_id: str):
        if (r := rate_limited(request, "personas", settings.rate_get_per_min)) is not None:
            return r
        p = personas_reg().get(persona_id)
        if p is None:
            return _err("not_found", 404)
        idx = ready_index()
        return p.detail(lambda vid: idx.video_obj(vid) if vid in idx.videos else None)

    # ------------------------------------------------------------------ viz (v5)

    trends_lock = threading.Lock()

    def trends_for(idx: SearchIndex) -> Trends:
        with trends_lock:  # one build at a time; later callers get the cached result
            cur = app.state.trends
            if cur is None or cur[0] is not idx:
                cur = (idx, Trends.build(idx))
                app.state.trends = cur
            return cur[1]

    @app.get("/api/viz/trends")
    async def viz_trends(request: Request, channel: str = "all"):
        if channel not in ("all", "ko", "en"):
            raise BadRequest("params")
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        tr = await run_in_threadpool(trends_for, idx)
        return {"channel": channel, **tr.series(channel)}

    @app.get("/api/viz/trends/{term}/moments")
    async def viz_trend_moments(request: Request, term: str, period: str = "", channel: str = "all", limit: int = 12):
        if (term not in TERMS_BY_ID or not PERIOD_RE.match(period) or channel not in ("all", "ko", "en")
                or not (1 <= limit <= MAX_MOMENTS)):
            raise BadRequest("params")
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        idx = ready_index()
        tr = await run_in_threadpool(trends_for, idx)
        if period not in tr.periods:
            raise BadRequest("params")
        total, results = await run_in_threadpool(tr.moments, idx, term, period, channel, limit)
        t = TERMS_BY_ID[term]
        return {"term": {"id": t.id, "label": {"ko": t.ko, "en": t.en}}, "period": period,
                "channel": channel, "total": total, "results": results}

    @app.get("/api/viz/heat")
    async def viz_heat(request: Request, q: str = "", v: str = ""):
        q = q.strip()
        vids = [x for x in v.split(",") if x]
        if (not (1 <= len(q) <= MAX_Q) or not (1 <= len(vids) <= MAX_HEAT_VIDEOS)
                or len(set(vids)) != len(vids) or not all(VIDEO_ID_RE.match(x) for x in vids)):
            raise BadRequest("params")
        if (r := rate_limited(request, "search", settings.rate_search_per_min)) is not None:
            return r

        def do() -> dict:
            return heat(ready_index(), q, vids)

        body, err = await search_work(request, do)
        if err is not None:
            return err
        return {"q": q, **body}

    def insights_or_none() -> Insights | None:
        ins: Insights | None = app.state.insights
        return ins if ins is not None and len(personas_reg()) else None

    def video_obj_or_none(vid: str) -> dict | None:
        idx = ready_index()
        return idx.video_obj(vid) if vid in idx.videos else None

    @app.get("/api/viz/debates")
    async def viz_debates(request: Request):
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        ins = insights_or_none()
        if ins is None:
            return _err("not_found", 404)
        return await run_in_threadpool(ins.debates, personas_reg(), video_obj_or_none)

    @app.get("/api/viz/journeys")
    async def viz_journeys(request: Request):
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        ins = insights_or_none()
        if ins is None:
            return _err("not_found", 404)
        return await run_in_threadpool(ins.journeys, personas_reg(), video_obj_or_none)

    @app.get("/api/viz/network")
    async def viz_network(request: Request):
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        ins = insights_or_none()
        if ins is None:
            return _err("not_found", 404)
        return await run_in_threadpool(ins.network, personas_reg())

    @app.get("/api/viz/map")
    async def viz_map(request: Request):
        if (r := rate_limited(request, "viz", settings.rate_get_per_min)) is not None:
            return r
        pm: PeopleMap | None = app.state.people_map
        if pm is None or not len(personas_reg()):
            return _err("not_found", 404)
        return pm.payload(personas_reg())

    # ------------------------------------------------------------------ answers

    @app.get("/api/answers/{answer_id}")
    async def answer(request: Request, answer_id: str):
        if (r := rate_limited(request, "answers", settings.rate_get_per_min)) is not None:
            return r
        st: AnswerStore | None = app.state.store
        rec = await run_in_threadpool(st.get, answer_id) if st is not None else None
        if rec is None:
            return _err("not_found", 404)
        # One answer is one answer: the earlier turns are shared only via /api/threads.
        rec.pop("parent_id", None)
        rec.pop("owner_hash", None)
        return with_persona(rec)

    @app.post("/api/threads")
    async def share_thread(request: Request):
        """Mint (idempotently) a share id for the conversation ending at an answer. Only
        these ids open a whole thread; a plain answer id shows that one answer only."""
        if (r := rate_limited(request, "answers", settings.rate_get_per_min)) is not None:
            return r
        try:
            too_big = int(request.headers.get("content-length") or 0) > MAX_SHARE_BODY
        except ValueError:
            too_big = True
        if too_big:
            return _err("payload_too_large", 413)
        try:
            data = json.loads(await request.body())
        except ValueError:
            raise BadRequest("body") from None
        aid = data.get("answer_id") if isinstance(data, dict) else None
        if not isinstance(aid, str) or not aid:
            raise BadRequest("answer_id")
        # 404 (not 403) for a missing or wrong key: whether the answer exists stays hidden.
        owner = owner_hash(data.get("owner_key"), settings.owner_key_pepper)
        st: AnswerStore | None = app.state.store
        res = await run_in_threadpool(st.share_thread, aid, owner) if (st is not None and owner) else None
        if res is None:
            return _err("not_found", 404)
        return res

    @app.get("/api/threads/{thread_id}")
    async def thread(request: Request, thread_id: str):
        if (r := rate_limited(request, "answers", settings.rate_get_per_min)) is not None:
            return r
        st: AnswerStore | None = app.state.store
        res = await run_in_threadpool(st.shared_thread, thread_id) if st is not None else None
        if res is None:
            return _err("not_found", 404)
        for t in res["turns"]:
            # Order is the link; a truncated thread must not hand out the id before it.
            t.pop("parent_id", None)
            t.pop("owner_hash", None)
            with_persona(t)
        return res

    def aux_wait() -> float:
        return min(settings.llm_aux_queue_timeout, settings.llm_queue_timeout)

    def will_rewrite(history: list[dict]) -> bool:
        return bool(history) and settings.rewrite_timeout > 0 and getattr(app.state.llm, "configured", False)

    async def rewrite_query(q: str, history: list[dict]) -> tuple[str, bool]:
        llm = app.state.llm
        if not will_rewrite(history):
            return q, False
        async with app.state.llm_gate.try_slot(aux_wait()) as ok:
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

    def will_expand(lang: str, persona_lang: str | None = None) -> bool:
        """Normal asks: for question languages in EXPAND_LANGS. Persona asks: when the
        question language differs from the language the person speaks in their videos."""
        wanted = (lang in ("ko", "en") and persona_lang in ("ko", "en") and lang != persona_lang
                  if persona_lang is not None else lang in settings.expand_langs)
        return wanted and settings.expand_timeout > 0 and getattr(app.state.llm, "configured", False)

    async def expand_terms(search_q: str, lang: str, persona_lang: str | None = None) -> tuple[str, bool]:
        """(key terms of the query in the other corpus language, ran). terms is "" if
        skipped or unusable; ran is False when it was wanted but did not run (queue full,
        LLM failure), so the answer is not cached as if retrieval had been complete.
        Uses the short-call slot like the rewrite and is skipped when that queue is full."""
        if not will_expand(lang, persona_lang):
            return "", True
        async with app.state.llm_gate.try_slot(aux_wait()) as ok:
            if not ok:
                log.info("expansion skipped: llm queue full")
                return "", False
            try:
                text = await app.state.llm.complete(expansion_messages(search_q, lang), max_tokens=60,
                                                    timeout=settings.expand_timeout, temperature=0.0)
            except LLMError as e:
                log.info("expansion skipped: %s", e)
                return "", False
        return parse_expansion(clean_model_text(text), lang, search_q), True

    async def make_followups(q: str, answer: str, titles: list[str], lang: str,
                             messages: list[dict] | None = None,
                             parse: Callable[..., list[str]] | None = None) -> list[str]:
        """`messages` and `parse` override the default follow-up prompt and parser (persona asks)."""
        llm = app.state.llm
        if not settings.followups_enabled or settings.followups_timeout <= 0 or not getattr(llm, "configured", False):
            return []
        async with app.state.llm_gate.try_slot(aux_wait()) as ok:
            if not ok:
                log.info("followups skipped: llm queue full")
                return []
            try:
                text = await llm.complete(messages or followup_messages(q, answer, titles, lang), max_tokens=200,
                                          timeout=settings.followups_timeout, temperature=0.5)
            except LLMError as e:
                log.info("followups skipped: %s", e)
                return []
        return (parse or parse_followups)(clean_model_text(text), lang, question=q)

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

    async def persona_followups(pp, profile: dict, q: str, answer: str, lang: str) -> list[str]:
        try:
            messages = pp.persona_followup_messages(profile, q, answer, lang)
        except Exception as e:  # noqa: BLE001 - follow-ups are optional
            log.warning("persona followups skipped: %s", type(e).__name__)
            return []
        parse = getattr(pp, "parse_persona_followups", None)
        return await make_followups(q, answer, [], lang, messages, parse) if messages else []

    def persona_verifiers(pp, profile: dict) -> list[Verifier]:
        """The configured verifiers, with verify.answer_verifier replaced by the persona
        verifier (persona_prompts.make_persona_verifier) when the prompt module has one;
        plus an optional extra persona_prompts.persona_verifier hook."""
        fns = list(app.state.verifiers)
        make = getattr(pp, "make_persona_verifier", None)
        if callable(make):
            try:
                pv = make(profile)
            except Exception as e:  # noqa: BLE001 - becomes a verifier error: shown, not stored
                err = e

                def pv(draft: AnswerDraft) -> None:
                    raise err

                pv.__name__ = "make_persona_verifier"
            fns = [pv if fn is answer_verifier else fn for fn in fns]
        hook = getattr(pp, "persona_verifier", None)
        if callable(hook):
            fns.append(hook)
        return fns

    def enforce_persona_rules(draft: AnswerDraft, pp) -> None:
        """After the verifiers: a persona answer with a no-store flag (or a failed check) is
        not stored or cached, and a failed check still tells the client it is unverified."""
        flags: set[str] = set()
        for name, data in draft.events:
            if name == "quality" and isinstance(data, dict):
                flags |= {f for f in data.get("flags") or [] if isinstance(f, str)}
        if isinstance(draft.flags.get("verify"), str):
            flags |= set(draft.flags["verify"].split("+"))
        no_store = set(PERSONA_NO_STORE_FLAGS)
        for attr in ("PERSONA_BLOCKING", "PERSONA_NO_CACHE", "PERSONA_NO_STORE"):
            no_store |= set(getattr(pp, attr, ()) or ())
        hit = flags & no_store
        failed = any(k.startswith("verifier_error") for k in draft.flags)
        if hit or failed:
            draft.persist = False
            draft.flags["persona_no_store"] = "+".join(sorted(hit)) or "verifier_error"
        if failed and not any(name == "quality" for name, _ in draft.events):
            draft.events.append(("quality", {"quality": "unverified", "flags": ["verifier_error"]}))

    async def run_verifiers(draft: AnswerDraft, fns: list[Verifier] | None = None) -> None:
        """Hook point between the finished answer stream and storing/caching. `fns`
        defaults to the configured verifiers (persona asks pass their own list)."""
        for fn in (app.state.verifiers if fns is None else fns):
            try:
                if inspect.iscoroutinefunction(fn):
                    await fn(draft)
                else:
                    res = await run_in_threadpool(fn, draft)
                    if inspect.isawaitable(res):
                        await res
            except Exception as e:  # noqa: BLE001 - a broken check must not break the answer
                draft.persist = False
                draft.flags[f"verifier_error:{getattr(fn, '__name__', 'fn')}"] = type(e).__name__
                log.warning("answer verifier failed: %s", type(e).__name__)

    def save(rec: dict) -> bool:
        st: AnswerStore | None = app.state.store
        if st is None:
            return False
        try:
            st.put(rec)
            return True
        except Exception as e:  # noqa: BLE001 - sharing is best effort
            log.warning("answer store write failed: %s", type(e).__name__)
            return False

    def own_copy(rec: dict, owner: str) -> str | None:
        """Store a copy of a cached answer for another owner (turn 1); its id, or None.
        Remembered per cache entry so that one browser gets one copy."""
        copies: dict = rec.setdefault("copies", {})
        if owner in copies:
            return copies[owner]
        copy = {**rec, "answer_id": new_answer_id(), "created_ts": time.time(), "parent_id": None, "turn": 1,
                "owner_hash": owner}
        copy.pop("copies", None)
        new_id = copy["answer_id"] if save(copy) else None
        if new_id and len(copies) < 64:
            copies[owner] = new_id
        return new_id

    def resolve_history(turns: list[HistoryTurn], persona_id: str | None = None
                        ) -> tuple[list[dict], bool, dict | None]:
        """(history for the prompt, legacy, parent record).

        Turns given by answer_id are loaded from the store (unknown/expired ids are
        skipped, and so are answers of another mode: a persona conversation continues
        only that persona's answers, a normal one only normal answers); legacy {q, a}
        turns are used as sent. The parent of the new answer is the last turn, if it is
        an answer_id the store still has.
        """
        st: AnswerStore | None = app.state.store
        out, legacy, parent = [], False, None
        for t in turns:
            rec = None
            if t.answer_id:
                rec = st.get(t.answer_id) if st is not None else None
                if rec is not None and (rec.get("persona_id") or None) != persona_id:
                    rec = None
                if rec is not None:
                    out.append({"q": rec["q"], "a": rec["answer"]})
            elif t.q:
                legacy = True
                out.append({"q": t.q, "a": t.a or ""})
            parent = rec
        return trim_history(out), legacy, parent

    @app.post("/api/ask")
    async def ask(request: Request, body: AskBody):
        q = body.q.strip()
        if not q:
            raise BadRequest("q")
        f = make_filters(body.channel, body.date_from, body.date_to)
        ready_index()
        return await start_ask(request, AskPlan(
            q=q, k=body.k, filters=f, turns=(body.history or [])[-10:], owner_key=body.owner_key,
            channel=body.channel, date_from=body.date_from, date_to=body.date_to))

    @app.post("/api/personas/{persona_id}/ask")
    async def persona_ask(request: Request, persona_id: str, body: PersonaAskBody):
        q = body.q.strip()
        if not q:
            raise BadRequest("q")
        # Only references to stored answers: client-written {q, a} text never reaches the persona.
        if any(not t.answer_id or t.q is not None or t.a is not None for t in body.history or []):
            raise BadRequest("history")
        # Charged before the lookup, so that probing ids costs the same as asking.
        if (r := rate_limited(request, "ask", settings.rate_ask_per_min)) is not None:
            return r
        persona = personas_reg().get(persona_id) if PERSONA_ID_RE.match(persona_id) else None
        if persona is None:
            return _err("not_found", 404)
        ready_index()
        prompts = persona_prompts_module()
        if prompts is None:
            return _err("unavailable", 503, {"Retry-After": "60"})
        return await start_ask(request, AskPlan(
            q=q, k=body.k or max(1, min(MAX_K_ASK, settings.persona_k)), filters=Filters(videos=persona.video_set),
            turns=(body.history or [])[-10:], owner_key=body.owner_key, persona=persona, prompts=prompts,
            max_per_video=max(1, settings.persona_max_per_video), rate_checked=True))

    async def start_ask(request: Request, plan: AskPlan):
        """The answer pipeline behind /api/ask and /api/personas/{id}/ask: admission
        (rate limits, per-client share, LLM queue), then the SSE answer stream."""
        q, f, persona, pp = plan.q, plan.filters, plan.persona, plan.prompts
        pid = persona.id if persona is not None else None
        profile = persona.prompt_profile() if persona is not None else None
        if not plan.rate_checked and (r := rate_limited(request, "ask", settings.rate_ask_per_min)) is not None:
            return r
        lang = textproc.answer_language(q)
        turns = plan.turns
        history, legacy, parent = await run_in_threadpool(resolve_history, turns, pid)
        # Answers built on client-sent (legacy) history are never stored: the client
        # could put arbitrary text in the "assistant" turn.
        persist = not legacy and app.state.store is not None
        parent_id = parent["answer_id"] if (parent is not None and persist) else None
        turn = int(parent.get("turn") or 1) + 1 if parent_id else 1
        if turns:
            cache_key = None
        elif persona is None:
            cache_key = (_norm_q(q), plan.k, f)
        else:
            cache_key = ("persona", pid, str(getattr(pp, "PERSONA_PROMPT_VERSION", "")), _norm_q(q), plan.k)
        cache: AnswerCache = app.state.cache
        cached = cache.get(cache_key) if cache_key is not None else None
        owner = owner_hash(plan.owner_key, settings.owner_key_pepper)
        meta_extra = {"persona_id": pid} if persona is not None else {}
        stats = stats_of(request)
        gate: SlotGate = app.state.llm_gate
        ticket = None
        leave: Callable[[], None] | None = None
        if cached is None:
            # Fair share first: one client may have only a few answers in progress.
            leave = app.state.ask_inflight.try_enter(client_key(client_ip(request)))
            if leave is None:
                return over_share(request)
            if gate.admit_saturated():
                # Refuse before streaming: the queue is full, a retry later is the better answer.
                leave()
                gate.rejected += 1
                return busy_response(Busy(gate.retry_after(gate.position())), request)
        # The global ceiling is charged only now, for asks that will run.
        if (r := ask_global_limited()) is not None:
            if leave is not None:
                leave()
            return r
        if cached is None:
            # Counted as demand from now on, so that a burst is refused at the door.
            ticket = gate.reserve()
        rid = _RID.get()

        def release_ticket() -> None:
            if ticket is not None:
                ticket.release()

        def finish() -> None:
            release_ticket()
            if leave is not None:
                leave()

        async def events() -> AsyncIterator[bytes]:
            t0 = time.monotonic()
            stage = "cache"
            first: float | None = None
            try:
                if cached is not None:
                    stats["cache"] = "hit"
                    cached_id = cached["answer_id"]
                    if owner and cached_id and not same_owner(cached.get("owner_hash"), owner):
                        # Another browser's answer: give this one its own stored copy, so that
                        # its follow-ups and thread shares never point into someone else's.
                        cached_id = await run_in_threadpool(own_copy, cached, owner)
                    yield _sse("meta", {"answer_id": cached_id, "search_q": cached["search_q"], **meta_extra})
                    yield _sse("sources", {"sources": cached["sources"]})
                    for piece in _split_text(cached["answer"]):
                        yield _sse("token", {"t": piece})
                    if cached.get("quality"):
                        yield _sse("quality", cached["quality"])
                    if cached["followups"]:
                        yield _sse("followups", {"questions": cached["followups"]})
                    took = int((time.monotonic() - t0) * 1000)
                    yield _sse("done", {"answer_id": cached_id, "cached": True, "took_ms": took,
                                        "parent_id": None})
                    return
                stats["cache"] = "miss" if cache_key is not None else "skip"

                persona_lang = profile.get("lang") if profile is not None else None
                if will_rewrite(history) or will_expand(lang, persona_lang):
                    stage = "rewrite"
                    yield _sse("status", {"stage": "rewriting"})
                search_q, rewritten = await rewrite_query(q, history)
                # Cross-lingual expansion (e.g. Korean terms for an English question): used for
                # retrieval only; meta.search_q stays the clean query.
                expansion, expansion_ran = await expand_terms(search_q, lang, persona_lang)
                index_q = expand_query(search_q, expansion)

                stage = "search"
                yield _sse("status", {"stage": "searching"})
                # Not through the search gate: answers are already bounded by the LLM
                # admission above, and should not queue behind a burst of plain searches.
                hits, sources, degraded = await run_in_threadpool(run_search, index_q, plan.k, f, plan.max_per_video)
                # Provisional id: done.answer_id is authoritative (null if not stored).
                answer_id = new_answer_id() if (persist and hits) else None
                yield _sse("meta", {"answer_id": answer_id, "search_q": search_q, **meta_extra})
                yield _sse("sources", {"sources": sources})
                if not hits:
                    if persona is None:
                        yield _sse("token", {"t": _msg("no_sources", lang)})
                    else:
                        # In character and honest: nothing in their interviews; nothing stored.
                        yield _sse("token", {"t": pp.persona_no_evidence_text(profile, lang)})
                        yield _sse("quality", {"quality": "no_evidence", "flags": ["no_evidence"]})
                    yield _sse("done", {"answer_id": None, "cached": False, "parent_id": None,
                                        "took_ms": int((time.monotonic() - t0) * 1000)})
                    return

                stage = "llm"
                llm = app.state.llm
                if not llm_available(llm):
                    data = {"code": "llm_unavailable", "message": _msg("failed", lang), "request_id": rid}
                    if getattr(llm, "configured", False) and hasattr(llm, "retry_after"):
                        data["retry_after"] = llm.retry_after()
                    stats["llm"] = "open"
                    yield _sse("error", data)
                    return
                parts: list[str] = []
                allowed = q + "\n" + "\n".join(h.title + "\n" + h.text for h in hits)
                if persona is not None:
                    allowed += "\n" + " ".join([*persona.person["name"].values(), *persona.person["company"].values(),
                                                *persona.person.get("aliases", [])])
                sg = ScriptGuard(allowed=allowed, repair=make_repair(lang),
                                 verbatim=VerbatimTracker([h.text for h in hits]),
                                 max_cite=len(hits), lang=lang)
                tq = time.monotonic()
                release_ticket()
                async with gate.slot(settings.llm_queue_timeout):
                    stats["queue_ms"] = int((time.monotonic() - tq) * 1000)
                    yield _sse("status", {"stage": "generating"})
                    messages = (build_messages(q, hits, lang, history) if persona is None
                                else pp.build_persona_messages(profile, q, hits, lang, history))
                    async with aclosing(llm.stream(messages)) as pieces:
                        async for piece in pieces:
                            out = await sg.feed(piece)
                            if out:
                                if first is None:
                                    first = time.monotonic() - t0
                                parts.append(out)
                                yield _sse("token", {"t": out})
                            if sg.looping:  # stuck repeating one word: stop the model here
                                sg.abort()
                                break
                    out = await sg.flush()
                    if out:
                        parts.append(out)
                        yield _sse("token", {"t": out})
                answer = "".join(parts).strip()

                # ---- verification hook: after streaming, before follow-ups/storing ----
                stage = "verify"
                draft = AnswerDraft(q=q, search_q=search_q, lang=lang, answer=answer, hits=hits, sources=sources,
                                    history=history, verbatim_cut=sg.verbatim_cut,
                                    persist=bool(answer) and not sg.verbatim_cut and not sg.looping,
                                    persona=profile)
                checks = None
                if persona is not None:
                    draft.flags["persona"] = pid
                    checks = persona_verifiers(pp, profile)
                await run_verifiers(draft, checks)
                if persona is not None:
                    enforce_persona_rules(draft, pp)
                for name, data in draft.events:
                    yield _sse(name, data)

                stage = "followups"
                titles = list(dict.fromkeys(h.title for h in hits))
                if persona is None:
                    followups = await make_followups(q, answer, titles, lang) if answer and draft.followups else []
                else:
                    followups = (await persona_followups(pp, profile, q, answer, lang)
                                 if answer and draft.followups else [])
                if followups:
                    yield _sse("followups", {"questions": followups})

                stage = "store"
                rec = {
                    "answer_id": answer_id, "created_ts": time.time(), "q": q, "search_q": search_q,
                    "channel": plan.channel, "from": plan.date_from or None, "to": plan.date_to or None,
                    "sources": sources, "answer": answer, "followups": followups,
                    "parent_id": parent_id, "turn": turn, "owner_hash": owner,
                }
                if persona is not None:
                    rec["persona_id"] = pid
                for name, data in draft.events:
                    if name == "quality":
                        rec["quality"] = data  # replayed from the answer cache
                stored = None
                if answer_id and draft.persist and await run_in_threadpool(save, rec):
                    stored = answer_id
                # A replay must not hand out an id that was never stored.
                rec["answer_id"] = stored
                # Cache only answers built on complete retrieval: not on a degraded search
                # (a leg failed) or with a wanted expansion that did not run.
                if cache_key is not None and draft.persist and not legacy and not degraded and expansion_ran:
                    cache.put(cache_key, rec)
                took = int((time.monotonic() - t0) * 1000)
                yield _sse("done", {"answer_id": stored, "cached": False, "took_ms": took,
                                    "parent_id": parent_id if stored else None})
                log.info(
                    "ask rid=%s k=%d sources=%d history=%d legacy=%s rewritten=%s expanded=%s turn=%d "
                    "first_token=%.2fs total=%.2fs guard=%d/%d/%d bad_cite=%d latin=%d/%d repairs=%d "
                    "verbatim_cut=%s loop=%d persist=%s degraded=%s followups=%d flags=%s",
                    rid, plan.k, len(sources), len(history), legacy, rewritten, bool(expansion), turn,
                    first or -1, took / 1000, sg.detected, sg.repaired, sg.stripped, sg.bad_citations,
                    sg.latin_detected, sg.latin_repaired, sg.repair_calls, sg.verbatim_cut, sg.loop_dropped, draft.persist,
                    degraded or not expansion_ran, len(followups),
                    ",".join(f"{k}={v}" for k, v in draft.flags.items()) or "-",
                )
            except Busy as b:
                stats["busy"] = 1
                log.warning("ask busy at %s rid=%s", stage, rid)
                yield _sse("error", {"code": "busy", "message": _msg("busy", lang),
                                     "retry_after": b.retry_after, "request_id": rid})
            except LLMError as e:
                log.warning("ask failed at %s rid=%s: %s", stage, rid, e)
                data = {"code": "llm_unavailable", "message": _msg("failed", lang), "request_id": rid}
                llm = app.state.llm
                if hasattr(llm, "available") and not llm.available() and getattr(llm, "configured", False):
                    data["retry_after"] = llm.retry_after()
                yield _sse("error", data)
            except (asyncio.CancelledError, GeneratorExit):
                stats["disconnected"] = 1
                log.info("ask stopped at %s rid=%s: client disconnected", stage, rid)
                raise
            except Exception:
                log.exception("ask failed at %s rid=%s", stage, rid)
                yield _sse("error", {"code": "internal", "message": _msg("failed", lang), "request_id": rid})
            finally:
                finish()
                if first is not None:
                    stats["ft"] = f"{first:.2f}"

        return SSEResponse(
            events(),
            ping_interval=settings.sse_ping_interval,
            on_close=finish,
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"},
        )

    return app


def main_app() -> FastAPI:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return create_app()
