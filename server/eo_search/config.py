"""All environment-specific settings come from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    # Paths inside the container (mounted volumes).
    data_dir: str = field(default_factory=lambda: os.environ.get("DATA_DIR", "/data"))
    index_dir: str = field(default_factory=lambda: os.environ.get("INDEX_DIR", "/index"))
    # Writable folder for mutable state (shared answers). Empty = sharing disabled.
    # Never point this at the (read-only) index folder.
    state_dir: str = field(default_factory=lambda: os.environ.get("STATE_DIR", ""))

    # Persona data ("CEO와 대화"): people.json + profiles/, built offline by personas_build.py.
    # Missing or empty folder = the feature is off and the service runs as before.
    persona_dir: str = field(default_factory=lambda: os.environ.get("PERSONA_DIR", "/personas"))
    # personas_build.py only: window notes cache (transcript-derived). Empty = PERSONA_DIR/work.
    persona_work_dir: str = field(default_factory=lambda: os.environ.get("PERSONA_WORK_DIR", ""))
    # Sources per persona answer, and how many of them may come from one video (a persona
    # often has only one to three interviews).
    persona_k: int = field(default_factory=lambda: _int("PERSONA_K", 8))
    persona_max_per_video: int = field(default_factory=lambda: _int("PERSONA_MAX_PER_VIDEO", 4))

    # Embedding model.
    embed_model: str = field(default_factory=lambda: os.environ.get("EMBED_MODEL", "BAAI/bge-m3"))
    embed_max_len: int = field(default_factory=lambda: _int("EMBED_MAX_LEN", 512))
    embed_threads: int = field(default_factory=lambda: _int("EMBED_THREADS", 0))

    # OpenAI-compatible LLM.
    llm_base_url: str = field(default_factory=lambda: os.environ.get("LLM_BASE_URL", "").rstrip("/"))
    llm_api_key: str = field(default_factory=lambda: os.environ.get("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.environ.get("LLM_MODEL", ""))
    # Sent as `reasoning_effort` when non-empty (e.g. "none" for non-thinking answers).
    llm_reasoning_effort: str = field(default_factory=lambda: os.environ.get("LLM_REASONING_EFFORT", ""))
    llm_max_tokens: int = field(default_factory=lambda: _int("LLM_MAX_TOKENS", 1200))
    llm_concurrency: int = field(default_factory=lambda: _int("LLM_CONCURRENCY", 3))
    llm_queue_timeout: float = field(default_factory=lambda: _float("LLM_QUEUE_TIMEOUT", 20.0))
    llm_connect_timeout: float = field(default_factory=lambda: _float("LLM_CONNECT_TIMEOUT", 5.0))
    llm_first_token_timeout: float = field(default_factory=lambda: _float("LLM_FIRST_TOKEN_TIMEOUT", 30.0))
    llm_total_timeout: float = field(default_factory=lambda: _float("LLM_TOTAL_TIMEOUT", 120.0))
    # Longest silence between two streamed chunks once the answer has started.
    llm_read_timeout: float = field(default_factory=lambda: _float("LLM_READ_TIMEOUT", 30.0))
    # Retries of a failed answer call that has not streamed anything yet (fast failures only:
    # connection refused/reset, 429/5xx). 0 disables.
    llm_retries: int = field(default_factory=lambda: _int("LLM_RETRIES", 1))
    llm_retry_backoff: float = field(default_factory=lambda: _float("LLM_RETRY_BACKOFF", 0.5))
    # Circuit breaker: open after this many consecutive upstream failures, probe again after
    # LLM_BREAKER_RESET seconds.
    llm_breaker_failures: int = field(default_factory=lambda: _int("LLM_BREAKER_FAILURES", 5))
    llm_breaker_reset: float = field(default_factory=lambda: _float("LLM_BREAKER_RESET", 30.0))
    # Answers waiting for an LLM slot beyond this many are refused at once with `busy`.
    llm_max_queue: int = field(default_factory=lambda: _int("LLM_MAX_QUEUE", 12))
    # Starting guess (seconds) of how long an answer holds an LLM slot, for the wait
    # estimate before real timings exist. 0 = no estimate until the first answers finish.
    llm_expected_answer_seconds: float = field(default_factory=lambda: _float("LLM_EXPECTED_ANSWER_SECONDS", 8.0))
    # Optional calls (query rewrite, follow-up questions) wait at most this long for a slot.
    llm_aux_queue_timeout: float = field(default_factory=lambda: _float("LLM_AUX_QUEUE_TIMEOUT", 2.0))
    # Sampling. A low temperature keeps Korean answers from drifting into other scripts.
    llm_temperature: float = field(default_factory=lambda: _float("LLM_TEMPERATURE", 0.3))
    llm_top_p: float = field(default_factory=lambda: _float("LLM_TOP_P", 0.8))
    # Short auxiliary calls (seconds). 0 disables the feature.
    rewrite_timeout: float = field(default_factory=lambda: _float("LLM_REWRITE_TIMEOUT", 3.0))
    followups_timeout: float = field(default_factory=lambda: _float("LLM_FOLLOWUPS_TIMEOUT", 4.0))
    repair_timeout: float = field(default_factory=lambda: _float("LLM_REPAIR_TIMEOUT", 2.5))
    # Cross-lingual query expansion (key terms in the other corpus language) for questions in
    # these languages, e.g. Korean terms for an English question about a Korean company.
    expand_timeout: float = field(default_factory=lambda: _float("LLM_EXPAND_TIMEOUT", 3.0))
    expand_langs: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip() for x in os.environ.get("EXPAND_LANGS", "en").split(",") if x.strip()
        )
    )
    followups_enabled: bool = field(default_factory=lambda: _bool("FOLLOWUPS", True))

    # Optional cross-encoder rerank of the top fused candidates (CPU-heavy, see README).
    rerank: bool = field(default_factory=lambda: _bool("RERANK", False))
    rerank_model: str = field(default_factory=lambda: os.environ.get("RERANK_MODEL", "BAAI/bge-reranker-v2-m3"))
    rerank_top_n: int = field(default_factory=lambda: _int("RERANK_TOP_N", 30))
    rerank_max_len: int = field(default_factory=lambda: _int("RERANK_MAX_LEN", 320))

    # Answers: in-memory cache for repeated questions, and share links kept on disk.
    answer_cache_ttl: float = field(default_factory=lambda: _float("ANSWER_CACHE_TTL", 900.0))
    answer_cache_size: int = field(default_factory=lambda: _int("ANSWER_CACHE_SIZE", 256))
    share_days: int = field(default_factory=lambda: _int("SHARE_DAYS", 30))
    # Optional secret mixed into the stored hash of each browser's owner key (see store.owner_hash).
    owner_key_pepper: str = field(default_factory=lambda: os.environ.get("OWNER_KEY_PEPPER", ""), repr=False)
    share_max_rows: int = field(default_factory=lambda: _int("SHARE_MAX_ROWS", 200000))

    # HTTP.
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()
        )
    )
    # Use CF-Connecting-IP as the client IP. Off by default: turn it on only when every
    # request arrives through Cloudflare (e.g. a tunnel connector).
    trust_cf_header: bool = field(default_factory=lambda: _bool("TRUST_CF_CONNECTING_IP", False))
    # Peers whose CF-Connecting-IP header is believed: "private" (loopback and private
    # networks, e.g. a tunnel container on the compose network), "*" (any), or a
    # comma-separated list of CIDRs.
    trusted_proxies: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip() for x in os.environ.get("TRUSTED_PROXIES", "private").split(",") if x.strip()
        )
    )
    rate_ask_per_min: int = field(default_factory=lambda: _int("RATE_ASK_PER_MIN", 10))
    rate_search_per_min: int = field(default_factory=lambda: _int("RATE_SEARCH_PER_MIN", 60))
    # Ceiling on /api/ask across all clients (protects the shared LLM).
    rate_ask_global_per_min: int = field(default_factory=lambda: _int("RATE_ASK_GLOBAL_PER_MIN", 120))
    # Max (bucket, client) entries kept by the in-memory limiter (oldest evicted).
    rate_max_keys: int = field(default_factory=lambda: _int("RATE_MAX_KEYS", 100000))
    # Other GET endpoints (meta, videos, answers), one bucket per endpoint family.
    rate_get_per_min: int = field(default_factory=lambda: _int("RATE_GET_PER_MIN", 60))
    # Autocomplete fires while typing, so it gets its own, larger bucket.
    rate_suggest_per_min: int = field(default_factory=lambda: _int("RATE_SUGGEST_PER_MIN", 120))
    # /api/ready for anyone but loopback (the container healthcheck is not limited).
    rate_ready_per_min: int = field(default_factory=lambda: _int("RATE_READY_PER_MIN", 30))
    # Fair share: requests one client key may have in progress at once (429 above that).
    ask_max_inflight_per_client: int = field(default_factory=lambda: _int("ASK_MAX_INFLIGHT_PER_CLIENT", 2))
    search_max_inflight_per_client: int = field(
        default_factory=lambda: _int("SEARCH_MAX_INFLIGHT_PER_CLIENT", 4))
    # POST body cap. 16 KB leaves room for `history` (2 turns of up to 500 + 1,500 chars).
    max_body: int = field(default_factory=lambda: _int("MAX_BODY_BYTES", 16384))
    # SSE keep-alive comment (": ping") after this many idle seconds.
    sse_ping_interval: float = field(default_factory=lambda: _float("SSE_PING_INTERVAL", 10.0))

    # Search admission: queries run in worker threads, at most this many at once; more wait
    # in a bounded queue and get `busy` (503) when it is full or they waited too long.
    search_concurrency: int = field(default_factory=lambda: _int("SEARCH_CONCURRENCY", 8))
    search_max_queue: int = field(default_factory=lambda: _int("SEARCH_MAX_QUEUE", 64))
    search_queue_timeout: float = field(default_factory=lambda: _float("SEARCH_QUEUE_TIMEOUT", 15.0))
    # Seconds between purges of expired shared answers.
    store_purge_interval: float = field(default_factory=lambda: _float("STORE_PURGE_INTERVAL", 3600.0))


def get_settings() -> Settings:
    return Settings()
