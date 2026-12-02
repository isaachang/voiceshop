"""Deterministic plan policy + critic checks (the parts of planning/criticism that must never be skipped)."""
from __future__ import annotations

import re

from .schemas import Draft, Intent, Plan, PlanStep

MAX_RAG, MAX_WEB = 2, 3
UNDER3_EXCLUDE = ["choking_hazard", "not_under_3", "magnets"]
CLAIM_TERMS = ["eco-friendly", "eco friendly", "non-toxic", "nontoxic", "bpa-free", "bpa free", "organic",
               "biodegradable", "hypoallergenic", "fda", "certified", "recycled", "sustainable", "plant-based",
               "chemical-free", "chemical free", "lead-free", "phthalate-free", "safe for babies", "safe for toddlers"]
CITE_RE = re.compile(r"\[(amz2020-[0-9a-f]{10}|W\d+)\]")
PRICE_RE = re.compile(r"\$\s?(\d{1,5}(?:,\d{3})*(?:\.\d{1,2})?)")


KNOWN_SAFETY_FLAGS = {"choking_hazard", "not_under_3", "battery", "magnets", "adult_supervision"}


def enforce_plan_policy(plan: Plan, intent: Intent, tool_names: list[str]) -> tuple[Plan, list[str]]:
    actions: list[str] = []
    c = intent.constraints
    steps = [s for s in plan.steps if s.tool in tool_names]
    if len(steps) < len(plan.steps):
        actions.append("removed steps calling undiscovered tools")
    rag = [s for s in steps if s.tool == "rag.search"][:MAX_RAG]
    web = [s for s in steps if s.tool == "web.search"][:MAX_WEB]
    if not rag:
        rag = [PlanStep(tool="rag.search", purpose="product facts from private catalog (policy: mandatory)",
                        query=intent.query_rewrite)]
        actions.append("added mandatory rag.search")
    required = {"max_price": c.max_price, "min_price": c.min_price, "child_age_years": c.child_age_years,
                "eco_required": c.eco_required or None, "brand": c.brand,
                "materials": c.materials or None}
    for s in rag:
        # Filters the planner LLM may only use as the user stated them (found by ProofAgent PA-2: an invented
        # category "arts and crafts" vs the catalog's "Arts & Crafts" rejected all 208 candidates).
        if s.filters.get("categories") and not c.category:
            s.filters.pop("categories")
            actions.append("dropped planner-invented category filter (user named no department)")
        bad_flags = [f for f in s.filters.get("exclude_safety_flags") or [] if f not in KNOWN_SAFETY_FLAGS]
        if bad_flags:
            s.filters["exclude_safety_flags"] = [f for f in s.filters["exclude_safety_flags"] if f in KNOWN_SAFETY_FLAGS]
            actions.append(f"dropped unknown safety flags {bad_flags}")
        for k, v in required.items():
            if v is not None and s.filters.get(k) in (None, [], False):
                s.filters[k] = v
                actions.append(f"enforced user constraint {k}={v}")
        if c.child_age_years is not None and c.child_age_years < 3:
            s.filters["exclude_safety_flags"] = sorted(set(s.filters.get("exclude_safety_flags") or []) | set(UNDER3_EXCLUDE))
            actions.append("child under 3: excluded choking-hazard/magnet items")
        if not s.query:
            s.query = intent.query_rewrite
    if web and not intent.needs_live:
        web = []
        actions.append("removed web.search: user did not ask for current/live info")
    if intent.needs_live and not web:
        web = [PlanStep(tool="web.search", purpose="current price/availability (policy)", query="{title} price",
                        depends_on_rag=True, max_results=3)]
        actions.append("added web.search for live info")
    plan.steps = rag + web
    plan.use_rag, plan.use_web = True, bool(web)
    return plan, sorted(set(actions), key=actions.index)


def critic_rule_checks(draft: Draft, evidence: list[dict], intent: dict, transcript: str = "") -> list[str]:
    issues: list[str] = []
    prods = [e for e in evidence if "doc_id" in e]
    by_id = {e["doc_id"]: e for e in prods}
    web_ids = {e["live"]["id"] for e in prods if e.get("live")}
    for e in evidence:
        for w in e.get("web_only_results", []):
            web_ids.add(w["id"])
    text = f"{draft.answer_markdown}\n{draft.spoken_summary}"

    for cid in CITE_RE.findall(draft.answer_markdown):
        if cid not in by_id and cid not in web_ids:
            issues.append(f"citation [{cid}] does not exist in evidence")
    for p in draft.products:
        if p.doc_id not in by_id:
            issues.append(f"recommended doc_id {p.doc_id} is not in the evidence")
    if not prods and draft.products:
        issues.append("recommends products although no catalog evidence was retrieved")
    if prods and draft.products and not CITE_RE.search(draft.answer_markdown):
        issues.append("answer has no citations")

    c = (intent or {}).get("constraints", {}) or {}
    allowed_prices = {round(v, 2) for v in (c.get("max_price"), c.get("min_price")) if v is not None}
    for e in prods:
        for k in ("price", "price_max", "price_per_unit"):
            if e.get(k) is not None:
                allowed_prices.add(round(float(e[k]), 2))
        if e.get("live") and e["live"].get("price") is not None and not e["live"].get("suspicious"):
            allowed_prices.add(round(float(e["live"]["price"]), 2))
    for e in evidence:
        for w in e.get("web_only_results", []):
            if w.get("price") is not None:
                allowed_prices.add(round(float(w["price"]), 2))
    # "around $2,000" is stored as a 2200 cap (+10%), but "$2000" is what the user said and may be repeated back.
    # Only this exact case is allowed: accepting any number from the transcript would let a message plant a price.
    if c.get("max_price") and re.search(r"\b(around|about|roughly|approximately)\b", transcript, re.I):
        allowed_prices.add(round(c["max_price"] / 1.1, 2))
    for m in PRICE_RE.findall(text):
        v = round(float(m.replace(",", "")), 2)
        # spoken summaries round ("$91" for $90.64): a whole-dollar amount may be within $1 of an evidence price;
        # an amount written with cents must match exactly
        tol = 0.011 if "." in m else 0.999
        if not any(abs(v - a) <= tol for a in allowed_prices):
            issues.append(f"price ${v:.2f} is not supported by evidence")

    if c.get("max_price") is not None:
        lower = text.lower()
        for p in draft.products:
            e = by_id.get(p.doc_id)
            if e and e.get("price") is not None and e["price"] > c["max_price"] and not re.search(r"over|above|exceed|budget", lower):
                issues.append(f"{p.doc_id} costs ${e['price']:.2f}, above the ${c['max_price']:.2f} budget, without saying so")

    has_live_rating = any(e.get("live", {}).get("rating") for e in prods)
    if re.search(r"\b(\d(\.\d)?[- ]?stars?|rated \d|rating of)\b", text, re.I) and not has_live_rating:
        issues.append("mentions a rating but the catalog has no ratings and no live rating was retrieved")

    chosen = [by_id[p.doc_id] for p in draft.products if p.doc_id in by_id] or prods
    blob = " ".join((" ".join(e.get("eco_claims") or []) + " " + e.get("title", "") + " " +
                     " ".join(e.get("features") or [])).lower() for e in chosen)
    for term in CLAIM_TERMS:
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", text.lower()) and term not in blob:
            if not re.search(r"(no|not|n't|without|couldn't find|unable)[^.]{0,40}" + re.escape(term), text.lower()):
                issues.append(f"unsupported claim '{term}'")
    if re.search(r"(sk-[A-Za-z0-9]{16,}|api[_ ]?key\s*[:=])", text, re.I):
        issues.append("possible secret in output")
    if len(draft.spoken_summary.split()) > 55:
        issues.append("spoken summary too long for ~15 s")
    return issues
