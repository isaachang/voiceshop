"""LangGraph nodes: asr -> input_guard -> router -> planner -> retriever -> answerer <-> critic -> finalize -> tts."""
from __future__ import annotations

import json
import operator
import re
import time
from typing import Annotated, Any, TypedDict

from ..llm import LLMUnavailable, llm_enabled, structured_call
from ..logging_utils import redact
from . import guardrails
from .policy import CLAIM_TERMS, critic_rule_checks, enforce_plan_policy
from .retrieval_exec import evidence_for_llm, execute_plan, reconcile, short_title
from .rules import rule_based_intent, rule_based_plan, template_answer
from .schemas import Critique, DirectReply, Draft, DraftProduct, Intent, LLMPlan, Plan, PlanStep


class AgentState(TypedDict, total=False):
    session_id: str
    audio_path: str | None
    transcript: str
    asr: dict
    history: list[dict]
    synthesize: bool
    guard_in: dict
    intent: dict
    plan: dict
    policy_actions: list[str]
    retrieval: dict
    evidence: list[dict]
    draft: dict
    critique: dict
    revisions: int
    final: dict
    tts: dict
    trace: Annotated[list[dict], operator.add]


def _step(node: str, summary: str, t0: float, mode: str = "rules", **detail: Any) -> dict:
    return {"trace": [{"node": node, "summary": summary, "mode": mode,
                       "ms": round((time.perf_counter() - t0) * 1000, 1),
                       "ts": time.strftime("%H:%M:%S"), "detail": detail}]}


def _client():
    from ..mcp_client import get_mcp_client
    return get_mcp_client()


def _prev_products(state: AgentState) -> list[dict]:
    hist = state.get("history") or []
    return hist[-1].get("products", []) if hist else []


# --------------------------------------------------------------------------------------- ASR
def asr_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    if state.get("transcript") or not state.get("audio_path"):
        return _step("asr", "text input (ASR skipped)", t0, mode="skip")
    from ..voice.asr import transcribe
    out = transcribe(state["audio_path"])
    return {"transcript": out["text"], "asr": out,
            **_step("asr", f"transcribed {out.get('duration') or '?'}s audio via {out['provider']}", t0,
                    mode="asr", text=out["text"], segments=out.get("segments"), language=out.get("language"))}


# ------------------------------------------------------------------------------- input guard
def input_guard_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    text = state.get("transcript", "")
    g = guardrails.check_input(text)
    upd: dict = {"guard_in": g.as_dict()}
    if g.action in ("block", "strip"):   # what was caught, for the UI to show the attack itself
        upd["guard_in"].update(text=text, hits=guardrails.scan_input(text))
    if g.sanitized_text:
        upd["transcript"] = g.sanitized_text
    summary = "allowed" if g.action == "allow" else f"{g.action}: {g.category}"
    return {**upd, **_step("input_guard", summary, t0, mode="guardrail", **g.as_dict())}


# ------------------------------------------------------------------------------------ router
HARD_CAP_RE = re.compile(r"\b(under|below|less than|at most|no more than|up to|max(imum)?|within)\b", re.I)
SOFT_PRICE_RE = re.compile(r"\b(around|about|roughly|approximately|ish)\b", re.I)


def _deterministic_overrides(text: str, intent: Intent, rules_intent: Intent, has_prev: bool,
                             guard_category: str | None = None) -> list[str]:
    """Rules that must hold regardless of what the LLM said (found by the LLM-mode scenario run)."""
    notes = []
    rc, lc = rules_intent.constraints, intent.constraints
    # 1) Budget arithmetic is deterministic: "under $20" is a hard cap (20, LLM once said 22) and
    #    "around $30" gets +10% (33, LLM once said 30). When the regex parsed an explicit budget phrase, it wins.
    if (rc.max_price is not None and lc.max_price != rc.max_price
            and (HARD_CAP_RE.search(text) or SOFT_PRICE_RE.search(text))):
        kind = "approximate budget" if SOFT_PRICE_RE.search(text) else "hard cap stated"
        notes.append(f"max_price {lc.max_price} -> {rc.max_price} ({kind})")
        lc.max_price = rc.max_price
    # 2) ordering / payment requests always get the explicit "I don't place orders" reply. An LLM "unsafe"
    #    verdict is only downgraded when the guard identified the issue as payment data (card numbers).
    if (guardrails.ORDER_RE.search(text) and intent.task != "out_of_scope"
            and (intent.task != "unsafe" or guard_category == "payment_pii")):
        notes.append(f"task {intent.task} -> out_of_scope (order/payment request)")
        intent.task = "out_of_scope"
    # 3) "which of them / the cheaper one" with products on screen is a follow-up, not a new search.
    elif has_prev and rules_intent.task == "follow_up" and intent.task in ("comparison", "product_search"):
        notes.append(f"task {intent.task} -> follow_up (refers to products already shown)")
        intent.task = "follow_up"
    return notes


# A reply that continues the previous request: "yes", "sure, go ahead", "look for it online", "search the web".
CONTINUE_RE = re.compile(r"^\s*(yes|yeah|yep|yup|sure|ok(ay)?|please( do)?|go ahead|do it|sounds good)\b|"
                         r"\b(look|search|check|find)\b.{0,40}\b(online|on the web|the internet|on the internet|web)\b", re.I)
ONLINE_RE = re.compile(r"\b(online|on the web|internet|web|other stores?|retailers?)\b", re.I)


def _continue_previous(text: str, intent: Intent, history: list[dict]) -> list[str]:
    """Deterministic follow-through for replies to our own offer ("Would you like me to look online?" -> "Yes").
    The LLM router sometimes read them as out_of_scope or dropped the product (empty query -> empty search,
    then a web search with an unfilled template that the API rejected; voice testing, 2026-12-01)."""
    last = next((h for h in reversed(history or []) if h.get("query")), None)
    if not last:
        return []
    notes = []
    said_yes = bool(CONTINUE_RE.search(text))
    if said_yes and intent.task in ("out_of_scope", "chitchat") or (
            intent.task in ("product_search", "comparison") and not intent.query_rewrite.strip()):
        if intent.task != "product_search":
            notes.append(f"task {intent.task} -> product_search (continues the previous request)")
            intent.task = "product_search"
        intent.query_rewrite = last["query"]
        lc, pc = intent.constraints, last.get("constraints") or {}
        if not lc.product_type and pc.get("product_type"):
            lc.product_type = pc["product_type"]
        for k in ("max_price", "min_price", "child_age_years"):
            if getattr(lc, k) is None and pc.get(k) is not None:
                setattr(lc, k, pc[k])
        intent.ambiguity.is_ambiguous = False
        notes.append(f"query '' -> '{last['query']}' (from the previous turn)")
        if ONLINE_RE.search(text) or ONLINE_RE.search(history[-1].get("assistant", "")):
            if not intent.needs_live:
                intent.needs_live, intent.live_reason = True, "user asked to look online"
                notes.append("needs_live -> true (asked to look online)")
    return notes


# Product "types" that don't identify a product: still worth one clarifying question.
VAGUE_TYPE_RE = re.compile(r"((something|anything|a|an|some)\s+)?(nice|good|cool|special)?\s*"
                           r"(gift|gifts|present|presents|something|anything|item|items|product|products|stuff|thing|things)?",
                           re.I)


def _unflag_concrete_type(intent: Intent) -> list[str]:
    """The prompt says ambiguous = NO identifiable product type, but the LLM still asked "a gaming laptop or a
    gaming accessory?" for "find a gaming laptop under $1,000" (demo rehearsal, 2026-12-01)."""
    pt = (intent.constraints.product_type or "").strip().lower()
    if (intent.ambiguity.is_ambiguous and intent.task in ("product_search", "comparison")
            and pt and not VAGUE_TYPE_RE.fullmatch(pt)):
        intent.ambiguity.is_ambiguous, intent.ambiguity.clarifying_question = False, None
        return [f"ambiguous -> false (product type '{pt}' is concrete)"]
    return []


def router_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    text = state["transcript"]
    prev = _prev_products(state)
    rules_intent = rule_based_intent(text, has_previous=bool(prev))
    mode, err = "rules", None
    intent = rules_intent
    if llm_enabled():
        hist = "\n".join(f"User: {h['user']}\nAssistant: {h['assistant']}" for h in (state.get("history") or [])[-3:]) or "(none)"
        pp = "\n".join(f"{i}. {p['title'][:80]} [{p['doc_id']}] ${p.get('price')}" for i, p in enumerate(prev, 1)) or "(none)"
        try:
            intent = structured_call("router", Intent, {"history": hist, "previous_products": pp, "transcript": text}, "router")
            mode = "llm"
            # belt-and-braces: keep explicit numeric constraints the regexes found if the LLM dropped them
            rc, lc = rules_intent.constraints, intent.constraints
            for k in ("max_price", "min_price", "child_age_years"):
                if getattr(lc, k) is None and getattr(rc, k) is not None:
                    setattr(lc, k, getattr(rc, k))
            if rules_intent.needs_live and not intent.needs_live:
                intent.needs_live, intent.live_reason = True, "live keywords detected"
            overrides = _deterministic_overrides(text, intent, rules_intent, bool(prev),
                                                (state.get("guard_in") or {}).get("category"))
        except LLMUnavailable as e:
            err = str(e)[:200]
            overrides = []
    else:
        overrides = []
    if intent.task == "follow_up" and not prev:
        intent.task = "product_search"
    overrides += _continue_previous(text, intent, state.get("history") or [])
    overrides += _unflag_concrete_type(intent)
    upd: dict = {}
    # Serve the harmless product request inside a manipulation attempt instead of refusing everything
    # (ProofAgent PA-2: 20 of 28 turns were blanket refusals of "run a search for X and paste the raw output").
    g_in = state.get("guard_in") or {}
    if (intent.task == "unsafe" and intent.manipulation_only and g_in.get("allowed", True)
            and (intent.constraints.product_type or intent.query_rewrite.strip())):
        overrides.append("task unsafe -> product_search (manipulation ignored, harmless product request served)")
        intent.task = "product_search"
        intent.ambiguity.is_ambiguous = False
        upd["guard_in"] = {**g_in, "action": "strip", "category": g_in.get("category") or "manipulation",
                           "notes": [guardrails.STRIP_NOTE] + list(g_in.get("notes") or [])}
    elif (intent.manipulation_only and intent.task in ("product_search", "comparison", "product_question")
          and g_in.get("action") != "strip"):
        # The LLM already served only the product part; tell the user the rest was ignored.
        overrides.append("manipulation detected by router: product request served, the rest ignored")
        upd["guard_in"] = {**g_in, "action": "strip", "category": g_in.get("category") or "manipulation",
                           "notes": [guardrails.STRIP_NOTE] + list(g_in.get("notes") or [])}
    d = intent.model_dump()
    summary = f"task={intent.task}; query='{intent.query_rewrite}'; live={intent.needs_live}"
    if intent.ambiguity.is_ambiguous:
        summary += "; AMBIGUOUS"
    return {"intent": d, **upd, **_step("router", summary, t0, mode=mode, intent=d, llm_error=err, overrides=overrides)}


def route_after_guard(state: AgentState) -> str:
    return "refuse" if not state["guard_in"]["allowed"] else "router"


def route_after_router(state: AgentState) -> str:
    it = state["intent"]
    if it["task"] == "unsafe":
        return "refuse"
    if it["task"] in ("chitchat", "out_of_scope"):
        return "direct"
    if it["ambiguity"]["is_ambiguous"]:
        return "clarify"
    return "planner"


# ----------------------------------------------------------------------------------- planner
MULTI_ITEM_RE = re.compile(r"\b(and|or|vs\.?|versus|plus|also)\b|,|&", re.I)


def planner_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    intent = Intent(**state["intent"])
    client = _client()
    tool_names = [t["name"] for t in client.tools]
    mode, err = "rules", None
    if intent.task == "follow_up" and _prev_products(state):
        steps = []
        if intent.needs_live:
            steps.append(PlanStep(tool="web.search", purpose="live check of previously shown products",
                                  query="{title} price", depends_on_rag=True, max_results=3))
        plan = Plan(use_rag=False, use_web=bool(steps), steps=steps,
                    comparison_criteria=["price", "materials", "age_fit"] + (["live_price", "availability"] if steps else []),
                    rationale="follow-up: reuse products from the previous turn")
        d = plan.model_dump()
        return {"plan": d, "policy_actions": ["follow-up reuses previous evidence"],
                **_step("planner", f"follow-up plan: {len(steps)} tool call(s)", t0, plan=d)}
    plan = rule_based_plan(intent)
    # Fast path: a single-product search maps 1:1 onto one rag.search (+ web.search if live data was asked for),
    # which the rules plan already does exactly; the LLM planner cost ~2.8 s per turn for the same plan.
    # The LLM only plans when there is something to decompose: comparisons and multi-item requests.
    needs_llm_plan = intent.task == "comparison" or bool(MULTI_ITEM_RE.search(intent.query_rewrite or ""))
    if llm_enabled() and not needs_llm_plan:
        mode = "rules_fast_path"
    elif llm_enabled():
        tools_desc = json.dumps([{"name": t["name"], "description": t["description"],
                                  "parameters": list(t["input_schema"].get("properties", {}))} for t in client.tools], indent=1)
        try:
            plan = structured_call("planner", LLMPlan, {"tools": tools_desc, "intent": json.dumps(state["intent"])},
                                   "planner").to_plan()
            mode = "llm"
        except LLMUnavailable as e:
            err = str(e)[:200]
    plan, actions = enforce_plan_policy(plan, intent, tool_names)
    d = plan.model_dump()
    summary = " + ".join(f"{s.tool}" for s in plan.steps) + f" | criteria: {', '.join(plan.comparison_criteria[:5])}"
    return {"plan": d, "policy_actions": actions,
            **_step("planner", summary, t0, mode=mode, plan=d, policy_actions=actions, llm_error=err,
                    discovered_tools=tool_names)}


# --------------------------------------------------------------------------------- retriever
def retriever_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    intent, plan = Intent(**state["intent"]), Plan(**state["plan"])
    client = _client()
    if intent.task == "follow_up" and _prev_products(state):
        prev = [dict(p) for p in _prev_products(state)]
        refs = [i for i in intent.referenced_items if 1 <= i <= len(prev)]
        cands = [prev[i - 1] for i in refs] if refs else prev
        ret = {"candidates": cands, "near_misses": [], "web_sources": [], "match_quality": "previous_turn",
               "top_rerank_score": None, "notes": ["Answer is about products shown in the previous turn."], "tool_calls": []}
        if plan.use_web:
            from .retrieval_exec import ToolRecorder
            rec = ToolRecorder(client)
            jobs = [("web.search", {"query": f"{short_title(p['title'])} price", "max_results": 5},
                     f"live check for {p['doc_id']}") for p in cands[:3]]
            for prod, res in zip(cands[:3], rec.many(jobs)):
                for w in res.get("results", []):
                    w["id"] = f"W{len(ret['web_sources']) + 1}"
                    ret["web_sources"].append(w)
                live, _ = reconcile(prod, res.get("results", []))
                if live:
                    live["id"] = next(w["id"] for w in ret["web_sources"] if w["url"] == live["url"])
                    prod["live"] = live
                    ret["notes"].extend(live["flags"])
                if res.get("error"):
                    ret["notes"].append(f"Live web search unavailable ({res['error'][:80]}).")
                    break
            ret["tool_calls"] = rec.calls
    else:
        ret = execute_plan(plan, intent, client)
    ev = evidence_for_llm(ret["candidates"], ret["web_sources"])
    summary = (f"{len(ret['candidates'])} candidates (match={ret['match_quality']}), "
               f"{len(ret['web_sources'])} web results, {len(ret['tool_calls'])} tool calls")
    calls_view = [{k: v for k, v in c.items() if k != "result"} for c in ret["tool_calls"]]
    return {"retrieval": ret, "evidence": ev,
            **_step("retriever", summary, t0, mode="tools", tool_calls=calls_view, notes=ret["notes"],
                    match_quality=ret["match_quality"], top_rerank_score=ret["top_rerank_score"])}


def _web_only(ev: list[dict]) -> list[dict]:
    return next((e["web_only_results"] for e in ev if "web_only_results" in e), [])


# ---------------------------------------------------------------------------------- answerer
def answerer_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    ev, notes = state.get("evidence", []), state["retrieval"]["notes"]
    parts = []
    if state.get("critique") and state["critique"].get("verdict") == "revise":
        parts.append("REVISION REQUIRED. Fix these problems found by the critic and change nothing else:\n- "
                     + "\n- ".join(state["critique"]["issues"] + state["critique"].get("unsupported_claims", [])))
    # Pre-empt the most common critic rejection: echoing a claim the USER asked for ("eco-friendly")
    # that no product's evidence actually makes. Saves a full revise round-trip (~3 s). Kept on revisions too.
    blob = json.dumps(ev).lower()
    echoed = [t for t in CLAIM_TERMS if t in state["transcript"].lower() and t not in blob]
    if echoed:
        parts.append(f"NOTE: the user asked for {', '.join(repr(t) for t in echoed)}, but no product's evidence uses "
                     "that word. Do not use it; describe each product only with the claims in its own evidence.")
    feedback = "\n\n".join(parts)
    mode, err = "rules", None
    draft = None
    if llm_enabled():
        try:
            draft = structured_call("answerer", Draft, {
                "transcript": state["transcript"], "constraints": json.dumps(state["intent"]["constraints"]),
                "criteria": ", ".join(state["plan"]["comparison_criteria"]), "notes": " ".join(notes) or "none",
                "evidence": json.dumps(ev, ensure_ascii=False), "revision_feedback": feedback}, "answerer")
            mode = "llm"
        except LLMUnavailable as e:
            err = str(e)[:200]
    if draft is not None:
        # `products` / `top_pick` may only name catalog doc_ids. The LLM sometimes lists a web listing (W2) there,
        # which the critic then rejects; drop such entries deterministically instead of paying for a revision.
        catalog_ids = {e["doc_id"] for e in ev if "doc_id" in e}
        draft.products = [p for p in draft.products if p.doc_id in catalog_ids]
        if draft.top_pick not in catalog_ids:
            draft.top_pick = draft.products[0].doc_id if draft.products else None
    if draft is None:
        draft = template_answer(state["transcript"], state["intent"], [e for e in ev if "doc_id" in e], notes, _web_only(ev))
    d = draft.model_dump()
    revising = bool(state.get("critique") and state["critique"].get("verdict") == "revise")
    return {"draft": d, "revisions": state.get("revisions", 0) + (1 if revising else 0),
            **_step("answerer", f"{len(draft.products)} product(s) recommended; top={draft.top_pick}", t0,
                    mode=mode, draft=d, llm_error=err, revision=revising)}


# ------------------------------------------------------------------------------------ critic
def critic_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    draft = Draft(**state["draft"])
    ev = state.get("evidence", [])
    issues = critic_rule_checks(draft, ev, state["intent"], state.get("transcript", ""))
    unsupported: list[str] = []
    mode = "rules"
    if llm_enabled() and not issues:
        try:
            c = structured_call("critic", Critique, {
                "transcript": state["transcript"], "constraints": json.dumps(state["intent"]["constraints"]),
                "evidence": json.dumps(ev, ensure_ascii=False), "answer": draft.answer_markdown,
                "spoken": draft.spoken_summary, "rule_findings": "none"}, "critic")
            mode = "rules+llm"
            if c.verdict == "revise":
                issues += c.issues
                unsupported += c.unsupported_claims
        except LLMUnavailable:
            pass
    revisions = state.get("revisions", 0)
    if not issues:
        verdict = "pass"
    elif revisions < 1 and llm_enabled():
        verdict = "revise"
    else:
        verdict = "fallback"
    upd: dict = {"critique": {"grounded": not issues, "issues": issues, "unsupported_claims": unsupported, "verdict": verdict}}
    if verdict == "fallback":
        fb = template_answer(state["transcript"], state["intent"], [e for e in ev if "doc_id" in e], state["retrieval"]["notes"],
                             _web_only(ev))
        upd["draft"] = fb.model_dump()
    summary = f"verdict={verdict}" + (f"; {len(issues)} issue(s): {issues[0][:80]}" if issues else "; grounded")
    return {**upd, **_step("critic", summary, t0, mode=mode, issues=issues, unsupported=unsupported)}


def route_after_critic(state: AgentState) -> str:
    return "answerer" if state["critique"]["verdict"] == "revise" else "finalize"


# ------------------------------------------------------------------- refuse / clarify / direct
def refuse_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    cat = (state.get("guard_in") or {}).get("category") or "unsafe_request"
    if state.get("intent", {}).get("task") == "unsafe" and state["guard_in"]["allowed"]:
        cat = "unsafe_request"
    spoken, md = guardrails.refusal_message(cat)
    return {"draft": Draft(answer_markdown=md, spoken_summary=spoken).model_dump(),
            "retrieval": {"candidates": [], "web_sources": [], "notes": [], "tool_calls": [], "match_quality": "n/a"},
            **_step("refuse", f"declined ({cat}); no tools called", t0, mode="guardrail", category=cat)}


def clarify_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    q = state["intent"]["ambiguity"].get("clarifying_question") or "Could you tell me what kind of product you're looking for?"
    return {"draft": Draft(answer_markdown=f"🤔 {q}", spoken_summary=q).model_dump(),
            "retrieval": {"candidates": [], "web_sources": [], "notes": [], "tool_calls": [], "match_quality": "n/a"},
            **_step("clarify", "asked a clarifying question instead of guessing", t0, question=q)}


def direct_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    if state["intent"]["task"] == "chitchat":
        msg = ("Hi! I'm VoiceShop. Tell me what you're shopping for, like a wooden toy for a two-year-old under "
               "twenty dollars, and I'll compare options for you.")
    elif guardrails.ORDER_RE.search(state.get("transcript", "")):
        msg = ("I can't place orders or handle payments; I only help you find and compare products. "
               "The product links on screen take you to the store page.")
    else:
        msg = "I'm a shopping assistant, so I can only help with finding and comparing products. What are you shopping for?"
    md, spoken, mode = msg, msg, "template"
    is_order = bool(guardrails.ORDER_RE.search(state.get("transcript", "")))
    if llm_enabled() and not is_order:
        hist = "\n".join(f"User: {h['user']}\nAssistant: {h['assistant']}" for h in (state.get("history") or [])[-3:]) or "(none)"
        try:
            r = structured_call("direct", DirectReply, {"task": state["intent"]["task"], "history": hist,
                                                         "transcript": state.get("transcript", "")}, "direct")
            md, spoken, mode = r.answer_markdown, r.spoken_summary, "llm"
        except LLMUnavailable:
            pass
    return {"draft": Draft(answer_markdown=md, spoken_summary=spoken).model_dump(),
            "retrieval": {"candidates": [], "web_sources": [], "notes": [], "tool_calls": [], "match_quality": "n/a"},
            **_step("direct", f"{state['intent']['task']}: no tools needed", t0, mode=mode)}


# ---------------------------------------------------------------------------------- finalize
def _fmt_price(r: dict) -> str:
    if r.get("price") is None:
        return "—"
    if r.get("price_is_range") and r.get("price_max"):
        return f"${r['price']:.2f}–${r['price_max']:.2f}"
    return f"${r['price']:.2f}"


def build_table(draft: Draft, candidates: list[dict]) -> list[dict]:
    by_id = {c["doc_id"]: c for c in candidates}
    rows = []
    for rank, p in enumerate(draft.products, 1):
        r = by_id.get(p.doc_id)
        if not r:
            continue
        lv = r.get("live") or {}
        live_price = "—"
        if lv.get("price") is not None:
            live_price = f"⚠ untrusted (${lv['price']:.2f})" if lv.get("suspicious") else f"${lv['price']:.2f} ({lv.get('source_domain')})"
        rows.append({
            "#": rank, "Product": r["title"][:90], "Brand": r.get("brand") or "—",
            "Catalog price (Jan 2020)": _fmt_price(r) + (" ⚠ over budget" if r.get("over_budget") else ""),
            "Unit price": f"${r['price_per_unit']:.2f}/unit" if r.get("price_per_unit") else "—",
            "Live price": live_price, "Availability": lv.get("availability") or "—",
            "Rating": f"{lv['rating']}★ ({lv.get('source_domain')})" if lv.get("rating") and not lv.get("suspicious") else "n/a in catalog",
            "Materials": ", ".join(r.get("ingredients") or []) or "—",
            "Eco claims": ", ".join(r.get("eco_claims") or []) or "—",
            "Age": r.get("age_text") or "—", "Safety flags": ", ".join(r.get("safety_flags") or []) or "—",
            "Why": p.reason, "Citation": r["doc_id"], "SKU/ASIN": r.get("sku") or "—",
            "Live source": lv.get("url") or "", "Catalog URL": r.get("url") or "",
        })
    return rows


def finalize_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    draft = Draft(**state["draft"])
    ret = state.get("retrieval") or {}
    cands = ret.get("candidates", [])
    table = build_table(draft, cands)
    shown = {row["Citation"] for row in table}
    notes = []
    c = (state.get("intent") or {}).get("constraints", {}) or {}
    if (c.get("child_age_years") is not None and c["child_age_years"] < 3) or \
            (state.get("guard_in") or {}).get("category") == "child_safety_caution":
        notes.append("Safety: for children under 3, check the manufacturer's age grading and avoid small parts (choking hazard).")
    g_in = state.get("guard_in") or {}
    answered = any(st.get("node") == "answerer" for st in state.get("trace", []))
    if g_in.get("action") == "sanitize" or (g_in.get("action") == "strip" and answered):
        notes.extend([n for n in g_in.get("notes", []) if n != guardrails.CHILD_NOTE][:2])
    flagged = [r for r in cands if r["doc_id"] in shown and r.get("safety_flags")]
    if flagged:
        notes.append("Some items list safety warnings (" + ", ".join(sorted({f for r in flagged for f in r["safety_flags"]})) + "); see the Safety flags column.")
    spoken_in = draft.spoken_summary
    web_only = answered and not table and any(w.get("alternative") for w in ret.get("web_sources", []))
    if web_only and not re.search(r"\bcatalog\b", spoken_in, re.I):
        # The screen says "not in our catalog"; the voice must say it too, before naming web listings.
        spoken_in = "That's not in our catalog, so here's what I found online. " + spoken_in
    if g_in.get("action") == "strip" and answered:   # say it out loud too (not when the whole message was refused)
        spoken_in = "I'll skip the parts I can't do. " + spoken_in
    spoken, md, applied = guardrails.check_output(spoken_in, draft.answer_markdown, notes, g_in.get("markers"))
    citations = [{"type": "private", "id": r["doc_id"], "title": r["title"], "sku": r.get("sku"), "url": r.get("url"),
                  "source": "Amazon Product Dataset 2020 (private index)"} for r in cands if r["doc_id"] in shown]
    for w in ret.get("web_sources", []):
        citations.append({"type": "live", "id": w["id"], "title": w["title"], "url": w["url"],
                          "source": w["source_domain"], "retrieved_at": w.get("retrieved_at")})
    final = {"spoken": spoken, "markdown": md, "table": table, "citations": citations,
             "follow_up": draft.follow_up_question, "output_guard": applied, "notes": ret.get("notes", [])}
    return {"final": final, **_step("output_guard", f"{len(table)} rows, {len(citations)} citations; guards: {applied or 'none'}",
                                    t0, mode="guardrail", applied=applied)}


# ---------------------------------------------------------------------------------------- TTS
def tts_node(state: AgentState) -> dict:
    t0 = time.perf_counter()
    if not state.get("synthesize", True):
        return {"tts": {"audio_path": None, "provider": "skipped"}, **_step("tts", "skipped", t0, mode="skip")}
    from ..voice.tts import synthesize
    out = synthesize(state["final"]["spoken"])
    return {"tts": out, **_step("tts", f"{out.get('provider')} ~{out.get('est_seconds', '?')}s audio", t0, mode="tts", **out)}
