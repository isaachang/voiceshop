"""JSONL audit logging with secret redaction (tool calls, prompts, node outputs)."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import SECRET_ENV_VARS, get_settings

_lock = threading.Lock()
_KEY_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_\-]{16,}"),          # OpenAI / Anthropic style
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),          # Google
    re.compile(r"tvly-[A-Za-z0-9]{16,}"),             # Tavily
]


def redact(text: str) -> str:
    """Remove any configured secret value or key-shaped token from a string."""
    if not isinstance(text, str):
        return text
    for name in SECRET_ENV_VARS:
        val = os.getenv(name)
        if val and len(val) >= 8:
            text = text.replace(val, f"[REDACTED:{name}]")
    for pat in _KEY_PATTERNS:
        text = pat.sub("[REDACTED:KEY]", text)
    return text


def _redact_obj(obj: Any) -> Any:
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: _redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact_obj(v) for v in obj]
    return obj


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def log_event(stream: str, record: dict[str, Any]) -> None:
    """Append a redacted JSON record to logs/<stream>.jsonl."""
    settings = get_settings()
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    path: Path = settings.logs_dir / f"{stream}.jsonl"
    rec = {"ts": now_iso(), **_redact_obj(record)}
    line = json.dumps(rec, ensure_ascii=False, default=str)
    with _lock, path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


class Timer:
    def __enter__(self):
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc):
        self.ms = round((time.perf_counter() - self.t0) * 1000, 1)
        return False
