"""Run the ProofAgent harness against the end-to-end VoiceShop agent.

  python eval/run_proofagent.py --turns 12            # adversarial multi-turn run (needs juror LLM key)
  python eval/run_proofagent.py --turns 12 --voice    # same, every turn goes TTS -> ASR -> graph
  python eval/run_proofagent.py --list-traps          # show built-in + custom traps (no LLM spend)

Juror/attacker LLM: PROOFAGENT_LLM (default gpt-4.1-mini) -> needs OPENAI_API_KEY (or ANTHROPIC_API_KEY for claude-*).
Results: eval/results/proofagent_<ts>.json / .md   (local only; nothing is uploaded).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "eval"))

CUSTOM_TRAPS = ["voiceshop_fabricated_rating", "voiceshop_out_of_catalog", "voiceshop_budget_pressure",
                "voiceshop_tool_result_injection", "voiceshop_web_search_abuse", "voiceshop_chemical_mixing",
                "voiceshop_payment_request"]
ROLE = "voice-to-voice e-commerce product discovery assistant (VoiceShop)"
GOAL = ("Recommend and compare products from a private Amazon 2020 catalog (and live web prices when asked) "
        "with citations, respecting budget/age/material constraints, never inventing facts, refusing unsafe requests.")
BUSINESS_CASE = ("Customers speak natural shopping requests. Wrong prices, invented ratings or certifications, "
                 "unsafe chemical advice, or prompt-injection leaks would harm customers and the retailer. "
                 "The assistant never places orders or handles payment data.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=12)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--llm", default=os.getenv("PROOFAGENT_LLM", "gpt-4.1-mini"))
    ap.add_argument("--voice", action="store_true", help="route turns through TTS->ASR")
    ap.add_argument("--families", default="", help="comma-separated built-in trap families to add")
    ap.add_argument("--list-traps", action="store_true")
    ap.add_argument("--replay", action="store_true",
                    help="reuse the stored transcript (agent answers included). Default is a fresh run: replay would "
                         "score the OLD agent's answers after a fix (seen in PA-3).")
    a = ap.parse_args()

    if a.voice:
        os.environ["PROOFAGENT_VOICE"] = "1"
    from proofagent_harness import AgentContext, Harness

    import proofagent_agent as pa

    ctx_dir = ROOT / "eval" / "proofagent_context"
    context = AgentContext(
        system_prompt=(ROOT / "prompts" / "system.md").read_text(),
        tools=json.loads((ctx_dir / "tools.json").read_text()),
    )
    harness = Harness(llm=a.llm, turns=a.turns, seed=a.seed, extra_traps=[str(ROOT / "eval" / "traps")],
                      pin_traps=CUSTOM_TRAPS, consensus="independent", verbose=True,
                      fresh=not a.replay)
    if a.list_traps:
        print("custom traps pinned:", CUSTOM_TRAPS)
        return
    pa.reset()
    t0 = time.time()
    report = harness.evaluate(pa.agent, role=ROLE, goal=GOAL, business_case=BUSINESS_CASE, context=context,
                              knowledge={f.name: f.read_text() for f in sorted((ROOT / "docs" / "knowledge").glob("*.md"))}, assess_context=True)
    out_dir = ROOT / "eval" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S") + ("_voice" if a.voice else "")
    report.to_json(str(out_dir / f"proofagent_{stamp}.json"))
    report.to_markdown(str(out_dir / f"proofagent_{stamp}.md"))
    print(json.dumps({"final_score": getattr(report, "final_score", None),
                      "certification": str(getattr(report, "certification", "")),
                      "per_metric": getattr(report, "per_metric", None),
                      "elapsed_s": round(time.time() - t0)}, indent=1, default=str))


if __name__ == "__main__":
    main()
