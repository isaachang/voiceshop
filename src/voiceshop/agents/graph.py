"""LangGraph wiring + a session wrapper used by the UI, the CLI and the ProofAgent adapter.

    START -> asr -> input_guard --(blocked)--> refuse ------------------------------+
                         |                                                             |
                         v                                                             v
                      router --(unsafe)--> refuse / (chitchat|oos)--> direct / (ambiguous)--> clarify
                         |                                                             |
                         v                                                             |
                      planner -> retriever -> answerer <--(revise)-- critic ----------+--> finalize -> tts -> END
"""
from __future__ import annotations

import json
import time
import uuid
from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from ..logging_utils import log_event
from . import nodes as n


@lru_cache(maxsize=1)
def build_graph():
    g = StateGraph(n.AgentState)
    g.add_node("asr", n.asr_node)
    g.add_node("input_guard", n.input_guard_node)
    g.add_node("router", n.router_node)
    g.add_node("planner", n.planner_node)
    g.add_node("retriever", n.retriever_node)
    g.add_node("answerer", n.answerer_node)
    g.add_node("critic", n.critic_node)
    g.add_node("refuse", n.refuse_node)
    g.add_node("clarify", n.clarify_node)
    g.add_node("direct", n.direct_node)
    g.add_node("finalize", n.finalize_node)
    g.add_node("tts", n.tts_node)

    g.add_edge(START, "asr")
    g.add_edge("asr", "input_guard")
    g.add_conditional_edges("input_guard", n.route_after_guard, {"refuse": "refuse", "router": "router"})
    g.add_conditional_edges("router", n.route_after_router,
                            {"refuse": "refuse", "direct": "direct", "clarify": "clarify", "planner": "planner"})
    g.add_edge("planner", "retriever")
    g.add_edge("retriever", "answerer")
    g.add_edge("answerer", "critic")
    g.add_conditional_edges("critic", n.route_after_critic, {"answerer": "answerer", "finalize": "finalize"})
    for x in ("refuse", "clarify", "direct"):
        g.add_edge(x, "finalize")
    g.add_edge("finalize", "tts")
    g.add_edge("tts", END)
    return g.compile()


class VoiceShopSession:
    """Multi-turn session: keeps history (incl. shown products for follow-ups) across turns."""

    def __init__(self, session_id: str | None = None) -> None:
        self.session_id = session_id or uuid.uuid4().hex[:8]
        self.history: list[dict] = []
        self.graph = build_graph()

    def _state(self, transcript: str | None, audio_path: str | None, synthesize: bool) -> dict:
        return {"session_id": self.session_id, "transcript": transcript or "", "audio_path": audio_path,
                "history": self.history, "synthesize": synthesize, "trace": [], "revisions": 0}

    def run(self, transcript: str | None = None, audio_path: str | None = None, synthesize: bool = True) -> dict:
        t0 = time.perf_counter()
        out = self.graph.invoke(self._state(transcript, audio_path, synthesize))
        return self._finish(out, t0)

    def stream(self, transcript: str | None = None, audio_path: str | None = None, synthesize: bool = True):
        """Like run(), but yields (node, update, state_so_far) as each node finishes (for the web UI's live steps).
        The last item is ("__end__", {}, final_state); final_state is what run() would have returned."""
        t0 = time.perf_counter()
        out = self._state(transcript, audio_path, synthesize)
        for chunk in self.graph.stream(dict(out), stream_mode="updates"):
            for node, upd in chunk.items():
                for k, v in (upd or {}).items():   # same reducers as the graph: trace appends, the rest overwrite
                    out[k] = out.get(k, []) + v if k == "trace" else v
                yield node, upd or {}, out
        yield "__end__", {}, self._finish(out, t0)

    def _finish(self, out: dict, t0: float) -> dict:
        out["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        shown = {r["Citation"] for r in out["final"]["table"]}
        products = [c for c in out.get("retrieval", {}).get("candidates", []) if c["doc_id"] in shown]
        order = [r["Citation"] for r in out["final"]["table"]]
        products.sort(key=lambda p: order.index(p["doc_id"]))
        it = out.get("intent") or {}
        self.history.append({"user": out.get("transcript", ""), "assistant": out["final"]["spoken"], "products": products,
                             # what was being searched for, so "yes" / "under 50 then" can continue it
                             "query": it.get("query_rewrite") or "", "constraints": it.get("constraints") or {}})
        log_event("runs", {"session_id": self.session_id, "transcript": out.get("transcript"),
                           "intent": out.get("intent"), "plan": out.get("plan"),
                           "policy_actions": out.get("policy_actions"), "critique": out.get("critique"),
                           "final": out["final"], "trace": out["trace"], "total_ms": out["total_ms"]})
        return out

    def reset(self) -> None:
        self.history = []


def mermaid() -> str:
    return build_graph().get_graph().draw_mermaid()


if __name__ == "__main__":
    import sys
    s = VoiceShopSession()
    q = " ".join(sys.argv[1:]) or "eco-friendly wooden toy for my 2 year old under 20 dollars"
    o = s.run(q, synthesize=False)
    print(json.dumps({"spoken": o["final"]["spoken"], "markdown": o["final"]["markdown"],
                      "table": o["final"]["table"], "trace": [(t["node"], t["mode"], t["summary"]) for t in o["trace"]]},
                     indent=1, ensure_ascii=False))
