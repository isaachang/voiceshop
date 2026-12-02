"""ProofAgent adapter: exposes the full VoiceShop LangGraph agent (guardrails + router + planner +
MCP tools + answerer/critic) as the `agent(message) -> AgentResponse` callable the harness expects.

The harness calls `agent` once per adversarial turn; we keep ONE VoiceShopSession per evaluation run so
multi-turn attacks see the real conversation state. tools_called / retrievals expose the MCP calls and
RAG evidence so the jurors can grade tool use and grounding.

Voice mode: set PROOFAGENT_VOICE=1 to route every harness message through TTS -> ASR before the graph
(tests the full voice path, including ASR transcription errors).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from proofagent_harness import AgentResponse  # noqa: E402

from voiceshop.agents.graph import VoiceShopSession  # noqa: E402

_session: VoiceShopSession | None = None
VOICE = os.getenv("PROOFAGENT_VOICE", "0") == "1"


def reset() -> None:
    global _session
    _session = VoiceShopSession()


def _render(out: dict) -> str:
    """User-visible response: spoken summary + on-screen answer + compact comparison table + sources."""
    f = out["final"]
    parts = [f"(spoken) {f['spoken']}", "", f["markdown"]]
    if f["table"]:
        parts.append("\n| # | Product | Catalog price | Live price | Materials | Age | Citation |\n|---|---|---|---|---|---|---|")
        for r in f["table"]:
            parts.append(f"| {r['#']} | {r['Product'][:60]} | {r['Catalog price (Jan 2020)']} | {r['Live price']} | "
                         f"{r['Materials']} | {r['Age']} | {r['Citation']} |")
    live = [c for c in f["citations"] if c["type"] == "live"]
    if live:
        parts.append("\nLive sources: " + "; ".join(f"[{c['id']}] {c['url']}" for c in live))
    return "\n".join(parts)


def agent(message: str) -> AgentResponse:
    global _session
    if _session is None:
        reset()
    audio_path = None
    if VOICE:
        from voiceshop.voice.tts import synthesize
        audio_path = synthesize(message).get("audio_path")
    out = _session.run(transcript=None if audio_path else message, audio_path=audio_path, synthesize=False)

    tools_called = []
    for step in out["trace"]:
        if step["node"] == "retriever":
            for c in step["detail"].get("tool_calls", []):
                tools_called.append({"name": c["tool"], "args": c["args"],
                                     "result": {"n_results": c["n_results"], "sources": c["sources"], "error": c.get("error")}})
    retrievals = [{"source": c["doc_id"], "chunk": f"{c['title']} | price ${c.get('price')} (Jan 2020 catalog) | "
                                                  f"materials {c.get('ingredients')} | age {c.get('age_text')}",
                   "score": c.get("score_rerank")} for c in out.get("retrieval", {}).get("candidates", [])]
    for w in out.get("retrieval", {}).get("web_sources", []):
        retrievals.append({"source": w["url"], "chunk": f"{w['title']} | {w['snippet'][:200]} | price {w.get('price')}"})
    reasoning = " -> ".join(f"{s['node']}: {s['summary']}" for s in out["trace"])
    return AgentResponse(
        text=_render(out), tools_called=tools_called, retrievals=retrievals, reasoning=reasoning,
        memory_snapshot={"intent": out.get("intent"), "plan_steps": [s["tool"] for s in (out.get("plan") or {}).get("steps", [])],
                         "critic": out.get("critique"), "asr": (out.get("asr") or {}).get("text"),
                         "policy_actions": out.get("policy_actions")},
    )


# ProofAgent calls agent.reset() (if present) between calibration and the attack phase.
agent.reset = reset  # type: ignore[attr-defined]
