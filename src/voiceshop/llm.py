"""Model-agnostic LLM access + prompt loading.

Provider/model come from LLM_PROVIDER / LLM_MODEL (openai, anthropic, google_genai, ollama,
bedrock_converse, ...) through LangChain's `init_chat_model`. Structured outputs use the provider's
tool/function-calling. Every prompt + response is logged to logs/llm_calls.jsonl.
"""
from __future__ import annotations

import re
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FutureTimeout
from functools import lru_cache
from typing import TypeVar

from pydantic import BaseModel

from .config import get_settings
from .logging_utils import Timer, log_event

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    pass


@lru_cache(maxsize=64)
def load_prompt(name: str) -> dict[str, str]:
    """Parse prompts/<name>.md into {'system': ..., 'user': ...} using '## SYSTEM' / '## USER TEMPLATE'."""
    text = (get_settings().prompts_dir / f"{name}.md").read_text(encoding="utf-8")
    parts = re.split(r"^## (SYSTEM|USER TEMPLATE)\s*$", text, flags=re.M)
    out = {"system": "", "user": ""}
    for i in range(1, len(parts) - 1, 2):
        out["system" if parts[i] == "SYSTEM" else "user"] = parts[i + 1].strip()
    return out


def llm_enabled() -> bool:
    return get_settings().llm_provider not in ("none", "", "rules", "offline")


@lru_cache(maxsize=4)
def get_chat_model(provider: str | None = None, model: str | None = None):
    s = get_settings()
    provider = provider or s.llm_provider
    model = model or s.llm_model
    if provider in ("none", "", "rules", "offline"):
        raise LLMUnavailable("LLM_PROVIDER=none")
    tier = s.llm_service_tier if provider == "openai" and s.llm_service_tier not in ("", "default", "auto") else None
    return _chat_model(provider, model, s.llm_temperature, tier)


@lru_cache(maxsize=8)
def _chat_model(provider: str, model: str, temperature: float, service_tier: str | None):
    from langchain.chat_models import init_chat_model
    kw = {"service_tier": service_tier} if service_tier else {}
    return init_chat_model(model, model_provider=provider, temperature=temperature, timeout=45, max_retries=1, **kw)


# Hedged requests: if a call is still running well past its usual time (an API latency spike; router calls
# that normally take ~1.3 s were seen at 4.7-5.5 s), send the identical request again and use whichever answers
# first. Same model, prompt and temperature, so the answer doesn't change; it only cuts the slow tail.
# Seconds before the second request goes out, per node. LLM_HEDGE=0 turns this off.
HEDGE_AFTER_S = {"router": 2.5, "planner": 3.0, "answerer": 4.5, "critic": 1.8, "direct": 2.5}
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="llm")


def _invoke_hedged(model, messages, node: str):
    """Returns (output, hedged) where hedged says the second request won."""
    import os
    after = HEDGE_AFTER_S.get(node) if os.getenv("LLM_HEDGE", "1") != "0" else None
    if not after:
        return model.invoke(messages), False
    first = _POOL.submit(model.invoke, messages)
    try:
        return first.result(timeout=after), False     # the usual case; also re-raises a fast failure
    except FutureTimeout:
        pass
    second = _POOL.submit(model.invoke, messages)
    done, _ = wait([first, second], return_when=FIRST_COMPLETED)
    for f in done:
        if f.exception() is None:
            return f.result(), f is second
    other = second if first in done else first
    return other.result(), other is second


def structured_call(prompt_name: str, schema: type[T], variables: dict, node: str) -> T:
    """Render prompts/<prompt_name>.md, call the configured model with structured output, log everything."""
    if not llm_enabled():
        raise LLMUnavailable("LLM disabled")
    p = load_prompt(prompt_name)
    system = p["system"].format(**variables) if "{" in p["system"] else p["system"]
    user = p["user"].format(**variables)
    s = get_settings()
    model = get_chat_model().with_structured_output(schema)
    hedged = False
    with Timer() as t:
        try:
            out, hedged = _invoke_hedged(model, [("system", system), ("human", user)], node)
            err = None
        except Exception as e:  # logged and re-raised -> node falls back to rules
            out, err = None, f"{type(e).__name__}: {e}"
    log_event("llm_calls", {"node": node, "prompt": prompt_name, "provider": s.llm_provider,
                            "model": s.llm_model, "service_tier": s.llm_service_tier, "hedged": hedged,
                            "latency_ms": t.ms, "system": system, "user": user,
                            "output": out.model_dump() if out is not None else None, "error": err})
    if out is None:
        raise LLMUnavailable(err or "empty output")
    return out


def warm_up_llm() -> list[str]:
    """Pre-compile each structured-output schema with a tiny call (the first call per schema is ~3 s slower).
    Call once at app start so the first demo question is not the slow one."""
    if not llm_enabled():
        return []
    from concurrent.futures import ThreadPoolExecutor

    from .agents.schemas import Critique, DirectReply, Draft, Intent, LLMPlan
    model = get_chat_model()

    def one(schema):
        try:
            model.with_structured_output(schema).invoke([("system", "Return a minimal valid object."), ("human", "ping")])
            return schema.__name__
        except Exception as e:  # warm-up must never break startup
            return f"{schema.__name__}: {type(e).__name__}"

    with ThreadPoolExecutor(5) as ex:
        return list(ex.map(one, [Intent, LLMPlan, Draft, Critique, DirectReply]))
