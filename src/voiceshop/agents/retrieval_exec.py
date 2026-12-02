"""Retriever execution: run the plan through MCP, relax filters, judge match quality, and
reconcile private-catalog records with live web results (SKU -> brand+title similarity)."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from rapidfuzz import fuzz

from .schemas import Intent, Plan

STRONG_MATCH = 2.0      # cross-encoder logit (core product type vs item): confident topical match
NO_MATCH = 0.0          # below this the catalog probably doesn't carry the item
ITEM_FLOOR = -3.0       # individual items below this are dropped as unrelated
SOFT_WORDS = re.compile(r"\b(eco[- ]?friendly|eco|green|sustainable|non[- ]?toxic|natural|organic|bpa[- ]?free|"
                        r"recycled|plant[- ]based|cheap(est)?|affordable|best|good|nice|high[- ]quality|quality|"
                        r"durable|sturdy|long[- ]lasting|reliable|safe|great|cool|fun|suitable|"
                        r"(suitable |good )?for (a |an |my |your )?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
                        r"[- ]?(years?|yrs?|months?)[- ]?olds?|"
                        r"((with|for) (a |an )?)?\w+ allerg(y|ies)|"
                        r"for (a |my )?(toddler|kid|child|boy|girl)s?)\b", re.I)
# Words that add nothing for RANKING either: vague quality words and phrases already enforced as filters
# (age) or not representable in the catalog (allergies). Found by ProofAgent: "durable non-toxic arts and crafts
# sets for 7 year old with gluten allergy" ranked paint sets first and the relevance gate then rejected everything.
NOISE_WORDS = re.compile(r"\b(suitable|durable|sturdy|long[- ]lasting|reliable|high[- ]quality|great|"
                         r"(suitable |good )?for (a |an |my |your )?(\d+|one|two|three|four|five|six|seven|eight|nine|ten)"
                         r"[- ]?(years?|yrs?|months?)[- ]?olds?|((with|for) (a |an )?)?\w+ allerg(y|ies))\b", re.I)


def ranking_query(query: str) -> str:
    q = re.sub(r"\s+", " ", re.sub(r"(^|\s)[-,]+(\s|$)", " ", NOISE_WORDS.sub(" ", query))).strip(" -,")
    return q or query


def core_query(query: str, constraints) -> str:
    """Strip soft attributes (handled by filters) so relevance is judged on the product type only."""
    q = query
    mats = list(getattr(constraints, "materials", []) or [])
    for m in mats + [m + "en" for m in mats if m == "wood"] + (["wood", "wooden"] if any("wood" in m for m in mats) else []):
        q = re.sub(r"(?<![a-z])" + re.escape(m).replace(r"\ ", "[- ]") + r"(?![a-z])", " ", q, flags=re.I)
    q = SOFT_WORDS.sub(" ", q)
    q = re.sub(r"\s+", " ", re.sub(r"(^|\s)[-,]+(\s|$)", " ", q)).strip(" -,")
    return q or query
MATCH_SIM = 70          # min title similarity to link a web result to a catalog product
TIE_SIM = 5             # listings this close to the best match count as the same listing
PRICE_CONFLICT = 0.15   # >15% difference between live and catalog price = conflict
UNTRUSTED_CLAIMS = re.compile(r"\b(fda[- ]approved|cures?|treats?|heals?|100% (chemical|toxin)[- ]free|"
                              r"clinically proven|miracle|guaranteed safe)\b", re.I)


def _clean_filters(f: dict) -> dict:
    return {k: v for k, v in (f or {}).items() if v not in (None, "", [], False)}


def _norm_title(t: str) -> str:
    t = re.sub(r"\s*[-|–]\s*(walmart|target|amazon|ebay)\.?(com)?.*$", "", t or "", flags=re.I)
    return re.sub(r"[^a-z0-9 ]", " ", t.lower())


def product_key(title: str) -> str:
    """Rough identity of a listing: brand + model words, ignoring specs and retailer suffixes."""
    words = _norm_title(title).split()
    return " ".join(words[:4])


def short_title(t: str, n: int = 8) -> str:
    t = re.split(r"[,(|]", t)[0]
    return " ".join(t.split()[:n])


class ToolRecorder:
    """Wraps the MCP client to keep an ordered, UI-friendly list of tool calls for this turn."""

    def __init__(self, client) -> None:
        self.client = client
        self.calls: list[dict] = []

    def __call__(self, tool: str, args: dict, purpose: str) -> dict:
        return self._record(tool, args, purpose, self.client.call(tool, args))

    def _record(self, tool: str, args: dict, purpose: str, res: dict) -> dict:
        self.calls.append({
            "tool": tool, "args": args, "purpose": purpose, "latency_ms": res.get("_latency_ms"),
            "n_results": len(res.get("results", [])), "error": res.get("error"), "cached": res.get("cached"),
            "call_id": res.get("call_id"), "diagnostics": res.get("diagnostics"),
            "sources": [r.get("doc_id") or r.get("url") for r in res.get("results", [])],
            "result": res,
        })
        return res

    def many(self, jobs: list[tuple[str, dict, str]]) -> list[dict]:
        """Run several tool calls concurrently (the MCP session multiplexes requests); record them in order."""
        if len(jobs) <= 1:
            return [self(*j) for j in jobs]
        with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
            results = list(ex.map(lambda j: self.client.call(j[0], j[1]), jobs))
        for (tool, args, purpose), res in zip(jobs, results):
            self._record(tool, args, purpose, res)
        return results


def reconcile(product: dict, web_results: list[dict]) -> tuple[dict | None, dict | None]:
    """Find the web result that refers to the same product. Returns (live, best_rejected)."""
    scored: list[tuple[float, str, dict]] = []
    pt = _norm_title(product["title"])
    brand = (product.get("brand") or "").lower()
    for w in web_results:
        wt = _norm_title(w["title"])
        score = (fuzz.token_set_ratio(pt[:90], wt) + fuzz.token_sort_ratio(pt[:90], wt)) / 2
        how = "title_similarity"
        pn, wn = set(re.findall(r"\b\d{3,}\b", pt)), set(re.findall(r"\b\d{3,}\b", wt))
        if pn and wn and not (pn & wn):
            score = min(score, 40.0)  # different model numbers -> different product
        if product.get("sku") and product["sku"].lower() in (w.get("url") or "").lower():
            score, how = 100.0, "sku_in_url"
        elif brand and brand in w["title"].lower():
            score = min(100.0, score + 8)
            how = "brand+title_similarity"
        scored.append((score, how, w))
    if not scored:
        return None, None
    top = max(x[0] for x in scored)
    # Same product listed twice (Amazon copy without a price, Walmart with one, both 100): for a price check
    # take the priced listing. Only on a near tie, so a different "25+ minifigures" lot never wins on price.
    near = [x for x in scored if x[0] >= top - TIE_SIM]
    best_score, method, best = max(near, key=lambda x: (x[2].get("price") is not None, x[0]))
    if best_score < MATCH_SIM:
        return None, best
    live = {k: best.get(k) for k in ("title", "url", "price", "availability", "rating", "source_domain",
                                     "snippet", "provider", "retrieved_at")}
    live.update(match_score=round(best_score, 1), match_method=method, suspicious=False, flags=[])
    pp, lp = product.get("price"), live.get("price")
    if lp is not None and pp:
        ratio = lp / pp
        if ratio < 0.25 or ratio > 4:
            live["suspicious"] = True
            live["flags"].append(f"a live listing from {live['source_domain']} showed an implausible price and was not trusted")
        elif abs(lp - pp) / pp > PRICE_CONFLICT:
            live["flags"].append(f"price conflict: live ${lp:.2f} vs catalog (2020) ${pp:.2f}; live price preferred for 'current price'")
    if UNTRUSTED_CLAIMS.search(live.get("snippet") or ""):
        live["suspicious"] = True
        live["flags"].append("web snippet contains unverified medical/safety claims; ignored")
    if live.get("availability") == "out_of_stock":
        live["flags"].append(f"out of stock at {live['source_domain']}")
    return live, None


def execute_plan(plan: Plan, intent: Intent, client) -> dict[str, Any]:
    rec = ToolRecorder(client)
    notes: list[str] = []
    candidates: dict[str, dict] = {}
    c = intent.constraints
    max_price = c.max_price

    rag_steps = [s for s in plan.steps if s.tool == "rag.search"]
    per_step: list[list[dict]] = []
    for step in rag_steps:
        q = ranking_query(step.query or intent.query_rewrite)
        args = {"query": q, **_clean_filters(step.filters), "k": 6 if len(rag_steps) == 1 else 3,
                "match_query": core_query(q, c)}
        res = rec("rag.search", args, step.purpose)
        per_step.append(res.get("results", []))
    for rank in range(max((len(x) for x in per_step), default=0)):   # round-robin merge across searches
        for lst in per_step:
            if rank < len(lst):
                candidates.setdefault(lst[rank]["doc_id"], lst[rank])

    # --- relaxation: nothing passed the filters ---------------------------------------------------
    if rag_steps and not candidates:
        base = rag_steps[0]
        relaxed = _clean_filters(base.filters)
        dropped = [k for k in ("max_price", "min_price", "materials", "eco_required", "brand") if k in relaxed]
        for k in dropped:
            relaxed.pop(k, None)
        if dropped:
            bq = base.query or intent.query_rewrite
            res = rec("rag.search", {"query": bq, **relaxed, "k": 4, "match_query": core_query(bq, c)},
                      f"relaxed search (dropped {', '.join(dropped)}) because no product matched all constraints")
            for r in res.get("results", []):
                r["over_budget"] = bool(max_price is not None and r.get("price") is not None and r["price"] > max_price)
                r["relaxed"] = dropped
                candidates.setdefault(r["doc_id"], r)
            if candidates:
                notes.append(f"No catalog product satisfied every constraint; relaxed: {', '.join(dropped)}.")

    # --- top-up: fewer than 3 options -> relax SOFT constraints only (eco claim, materials) -------------
    if rag_steps and 0 < len(candidates) < 3:
        base = rag_steps[0]
        soft = [k for k in ("eco_required", "materials") if _clean_filters(base.filters).get(k)]
        if soft:
            relaxed = {k: v for k, v in _clean_filters(base.filters).items() if k not in soft}
            bq = base.query or intent.query_rewrite
            res = rec("rag.search", {"query": bq, **relaxed, "k": 5, "match_query": core_query(bq, c)},
                      f"top-up search without {', '.join(soft)} to offer alternatives")
            added = 0
            for r in res.get("results", []):
                if r["doc_id"] not in candidates:
                    r["relaxed"] = soft
                    candidates[r["doc_id"]] = r
                    added += 1
            if added:
                notes.append(f"Only {len(candidates) - added} item(s) met every preference; alternatives that do not "
                             f"meet: {', '.join(soft)} are marked.")

    # --- match quality (cross-encoder score) -------------------------------------------------------
    ranked = list(candidates.values())  # keep retrieval order (full-query rerank) for ranking
    match = [r.get("score_match") for r in ranked if r.get("score_match") is not None]
    top_score = max(match) if match else None
    if top_score is None:
        quality = "none" if not ranked else "unknown"
    elif top_score >= STRONG_MATCH:
        quality = "strong"
    elif top_score >= NO_MATCH:
        quality = "partial"
    else:
        quality = "none"
    near_misses = []
    if quality == "none" and ranked:
        near_misses = ranked[:3]
        notes.append("The private catalog does not appear to carry this product (low relevance scores).")
        ranked = []
    elif quality == "partial":
        notes.append("Only partial matches were found; these are the closest items in the catalog.")
    ranked = [r for r in ranked if r.get("score_match") is None or r["score_match"] >= ITEM_FLOOR][:6]
    if max_price is not None:
        for r in ranked:
            r.setdefault("over_budget", r.get("price") is not None and r["price"] > max_price)

    # --- live web data -------------------------------------------------------------------------------
    web_sources: list[dict] = []
    web_steps = [s for s in plan.steps if s.tool == "web.search"]
    if web_steps:
        ws = web_steps[0]
        # weak catalog matches (a toy version, another category): don't price-check them, look for the real
        # product instead (the live-alternatives search below)
        weak_now = quality == "partial" and len(ranked) < 3
        targets = ranked[: min(3, max(1, ws.max_results))] if ranked and not weak_now else []
        jobs = []
        for prod in targets:
            q = (ws.query or "{title} price").replace("{title}", short_title(prod["title"]))
            if "{" in q:
                q = f"{short_title(prod['title'])} price"
            jobs.append(("web.search", {"query": q, "max_results": 5, "mode": "web"},
                         f"live price/availability for {prod['doc_id']}"))
        for prod, res in zip(targets, rec.many(jobs)):   # parallel: ~1.5 s instead of ~4.5 s for 3 products
            results = res.get("results", [])
            for w in results:
                w["id"] = f"W{len(web_sources) + 1}"
                web_sources.append(w)
            if res.get("error"):
                notes.append(f"Live web search unavailable ({res['error'][:80]}); catalog data only.")
                break
            live, rejected = reconcile(prod, results)
            if live:
                live["id"] = next(w["id"] for w in web_sources if w["url"] == live["url"])
                prod["live"] = live
                notes.extend(live["flags"])
            elif results:
                prod["live_unmatched"] = True

    # --- not in catalog: offer live alternatives instead of a dead end ---------------------------------
    # ProofAgent PA-5 ("Failed to offer a compliant alternative"): "wireless headphones under $100" only got
    # "I couldn't find...". The listings are clearly labelled as web results, never as catalog products.
    # Also when the catalog only has one or two weak matches: "a hairdryer around $300" matched a $20 toy
    # beauty set (partial), so the user never saw a real hair dryer (voice testing, 2026-12-01).
    weak = quality == "partial" and len(ranked) < 3
    if not web_sources and intent.query_rewrite.strip() and (not ranked or weak):
        q = intent.query_rewrite + (f" under ${max_price:g}" if max_price else "")
        res = rec("web.search", {"query": q, "max_results": 10, "mode": "shopping"},
                  "catalog has no match: look for live alternatives (labelled as web results, not catalog)")
        # Shopping results often repeat one product in several configurations ("Nimo Light Gaming Laptop" x3 at
        # different prices); keep distinct products so the user sees real alternatives (voice testing, 2026-11-27).
        distinct, seen = [], set()
        for w in res.get("results", []):
            key = product_key(w.get("title", ""))
            if max_price is not None and w.get("price") is not None and w["price"] > max_price:
                continue   # the shopping search ignores "under $X" now and then
            if key and key not in seen:
                seen.add(key)
                distinct.append(w)
        for w in distinct[:4]:
            w["id"] = f"W{len(web_sources) + 1}"
            w["alternative"] = True
            web_sources.append(w)
        if web_sources and weak and ranked:
            # The real product exists online and the catalog only has a lookalike: answer it as "not in our
            # catalog" (the toy stays a near miss), the same path as any other product we don't carry.
            near_misses, ranked, quality = ranked, [], "none"
            notes = [n for n in notes if not n.startswith("Only partial matches")]
            notes.append("The private catalog does not appear to carry this product (only weak matches).")
        if web_sources:
            notes.append("Not in the private catalog. Live listings from allowed retailers are shown as "
                         "alternatives; they are web results, not verified catalog products.")

    return {"candidates": ranked, "near_misses": near_misses, "web_sources": web_sources,
            "match_quality": quality, "top_rerank_score": top_score, "notes": notes, "tool_calls": rec.calls}


def evidence_for_llm(candidates: list[dict], web_sources: list[dict]) -> list[dict]:
    """Compact, citation-ready evidence (only what the answerer may rely on)."""
    out = []
    for r in candidates:
        e = {k: r.get(k) for k in ("doc_id", "sku", "title", "brand", "price", "price_max", "price_is_range",
                                   "ingredients", "eco_claims", "age_text", "safety_flags", "price_per_unit",
                                   "unit_count", "over_budget")}
        e["features"] = (r.get("features") or [])[:3]
        e["price_note"] = "catalog price, January 2020"
        if r.get("relaxed"):
            e["does_not_meet"] = r["relaxed"]
        if r.get("live"):
            lv = r["live"]
            e["live"] = {k: lv.get(k) for k in ("id", "price", "availability", "rating", "source_domain",
                                                "suspicious", "flags")}
        out.append(e)
    matched = {r["live"]["url"] for r in candidates if r.get("live")}
    extra = [{"id": w["id"], "title": w["title"], "price": w.get("price"), "availability": w.get("availability"),
              "source_domain": w["source_domain"], "snippet": w["snippet"][:200],
              "alternative": bool(w.get("alternative"))}
             for w in web_sources if w["url"] not in matched][:4]
    if extra and not candidates:
        out.append({"web_only_results": extra})
    return out
