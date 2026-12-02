"""Central configuration. Everything swappable is read from environment variables (.env)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _bool(name: str, default: bool) -> bool:
    v = _env(name, str(default)).lower()
    return v in {"1", "true", "yes", "on"}


def _list(name: str) -> list[str]:
    return [x.strip().lower() for x in _env(name).split(",") if x.strip()]


@dataclass(frozen=True)
class Settings:
    root: Path = ROOT
    raw_csv: Path = ROOT / "data" / "raw" / "amazon_2020.csv"
    products_parquet: Path = ROOT / "data" / "processed" / "products.parquet"
    index_dir: Path = ROOT / "data" / "index"
    prompts_dir: Path = ROOT / "prompts"
    logs_dir: Path = ROOT / "logs"
    fixtures_path: Path = ROOT / "eval" / "fixtures" / "web_fixtures.json"

    llm_provider: str = field(default_factory=lambda: _env("LLM_PROVIDER", "openai").lower())
    llm_model: str = field(default_factory=lambda: _env("LLM_MODEL", "gpt-4.1-mini"))
    llm_temperature: float = field(default_factory=lambda: float(_env("LLM_TEMPERATURE", "0") or 0))
    # OpenAI only. "priority" = same model, served faster for a higher per-token price (measured 2026-12-01:
    # router 1.8 -> 1.3 s, answerer 3.8 -> 2.2 s). "default" turns it off.
    llm_service_tier: str = field(default_factory=lambda: _env("LLM_SERVICE_TIER", "priority").lower())

    asr_provider: str = field(default_factory=lambda: _env("ASR_PROVIDER", "openai").lower())
    asr_model: str = field(default_factory=lambda: _env("ASR_MODEL", "gpt-4o-mini-transcribe"))
    local_whisper_model: str = field(default_factory=lambda: _env("LOCAL_WHISPER_MODEL", "base.en"))
    tts_provider: str = field(default_factory=lambda: _env("TTS_PROVIDER", "openai").lower())
    tts_model: str = field(default_factory=lambda: _env("TTS_MODEL", "gpt-4o-mini-tts"))
    tts_voice: str = field(default_factory=lambda: _env("TTS_VOICE", "alloy"))
    tts_speed: float = field(default_factory=lambda: float(_env("TTS_SPEED", "1.0") or 1.0))

    web_provider: str = field(default_factory=lambda: _env("WEB_SEARCH_PROVIDER", "none").lower())
    web_cache_ttl: int = field(default_factory=lambda: int(_env("WEB_CACHE_TTL_SECONDS", "180") or 180))
    web_rate_per_min: int = field(default_factory=lambda: int(_env("WEB_RATE_LIMIT_PER_MINUTE", "20") or 20))
    web_allowed_domains: list[str] = field(default_factory=lambda: _list("WEB_ALLOWED_DOMAINS"))
    web_blocked_domains: list[str] = field(default_factory=lambda: _list("WEB_BLOCKED_DOMAINS"))

    embed_model: str = field(default_factory=lambda: _env("EMBED_MODEL", "BAAI/bge-small-en-v1.5"))
    rerank_model: str = field(default_factory=lambda: _env("RERANK_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2"))
    use_reranker: bool = field(default_factory=lambda: _bool("USE_RERANKER", True))

    mcp_transport: str = field(default_factory=lambda: _env("MCP_TRANSPORT", "stdio").lower())
    mcp_http_url: str = field(default_factory=lambda: _env("MCP_HTTP_URL", "http://127.0.0.1:8765/mcp"))


def get_settings() -> Settings:
    return Settings()


# Names of env vars that hold secrets: used by guardrails to redact them from any output/log.
SECRET_ENV_VARS = [
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY", "SERPER_API_KEY",
    "BRAVE_API_KEY", "TAVILY_API_KEY", "PROOFAGENT_API_KEY", "AWS_SECRET_ACCESS_KEY",
]
