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

    # HTTP.
    allowed_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            o.strip().rstrip("/") for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()
        )
    )
    trust_cf_header: bool = field(default_factory=lambda: _bool("TRUST_CF_CONNECTING_IP", True))
    rate_ask_per_min: int = field(default_factory=lambda: _int("RATE_ASK_PER_MIN", 10))
    rate_search_per_min: int = field(default_factory=lambda: _int("RATE_SEARCH_PER_MIN", 60))


def get_settings() -> Settings:
    return Settings()
