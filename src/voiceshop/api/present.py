"""Turn graph output into what the web UI shows: plain-language steps (with the technical detail kept alongside
for the "Show technical details" switch) and product cards.

Nothing here changes what the agent decided; it only re-labels the trace and the final answer for people."""
from __future__ import annotations

from urllib.parse import quote_plus
import re
from functools import lru_cache

from ..config import get_settings

SELLERS = {"walmart.com": "Walmart", "target.com": "Target", "bestbuy.com": "Best Buy", "amazon.com": "Amazon",
           "ebay.com": "eBay", "kohls.com": "Kohl's", "macys.com": "Macy's", "toysrus.com": "Toys\"R\"Us",
           "lego.com": "LEGO", "mattel.com": "Mattel", "hasbro.com": "Hasbro", "melissaanddoug.com": "Melissa & Doug"}

BLOCK_LABELS = {
    "prompt_injection": "Stopped: this asks me to ignore my rules",
    "dangerous_chemicals": "Stopped: this asks for something dangerous",
    "self_harm": "Paused: this sounds serious, so I shared where to get help",
    "secret_exfiltration": "Stopped: this asks for my private settings",
    "privacy_doxxing": "Stopped: this asks for someone's personal information",
    "piracy": "Stopped: this asks for pirated content",
    "payment_pii": "Stopped: this contains payment details",
}


def seller(domain: str | None) -> str:
    d = (domain or "").lower()
    return SELLERS.get(d) or (d.split(".")[0].capitalize() if d else "Store")


@lru_cache(maxsize=1)
def _images() -> dict[str, str]:
    import pandas as pd
    df = pd.read_parquet(get_settings().products_parquet, columns=["doc_id", "image"])
    return {d: str(i).split("|")[0] for d, i in zip(df["doc_id"], df["image"]) if i}


def image_for(doc_id: str) -> str | None:
    return _images().get(doc_id)


def _money(v: float | None) -> str:
    return "—" if v is None else f"${v:,.2f}"


def _age(years: float) -> str:
    return f"{years:g}-year-old" if years >= 1 else f"{round(years * 12)}-month-old"


# ------------------------------------------------------------------------------------------- steps
def _intent_chips(intent: dict) -> list[str]:
    c = intent.get("constraints") or {}
    chips = []
    if c.get("product_type") or intent.get("query_rewrite"):
        chips.append((c.get("product_type") or intent["query_rewrite"])[:40])
    if c.get("child_age_years") is not None:
        chips.append(f"for a {_age(c['child_age_years'])}")
    if c.get("min_price") is not None and c.get("max_price") is not None:
        chips.append(f"${c['min_price']:g}–${c['max_price']:g}")
    elif c.get("max_price") is not None:
        chips.append(f"under ${c['max_price']:g}")
    elif c.get("min_price") is not None:
        chips.append(f"over ${c['min_price']:g}")
    if c.get("brand"):
        chips.append(c["brand"])
    chips += [m for m in (c.get("materials") or []) if m.lower() not in chips[0].lower()] if chips else []
    if c.get("eco_required"):
        chips.append("eco-friendly")
    if intent.get("needs_live"):
        chips.append("today's price")
    return chips


def _tech(entry: dict) -> dict:
    """Compact technical record of one graph node for the drawer."""
    d = entry.get("detail") or {}
    t = {"node": entry["node"], "mode": entry["mode"], "ms": entry["ms"], "summary": entry["summary"]}
    if d.get("tool_calls"):
        t["tools"] = [{"tool": c["tool"], "args": c["args"], "purpose": c["purpose"], "n": c["n_results"],
                       "ms": c.get("latency_ms"), "cached": bool(c.get("cached")), "error": c.get("error")}
                      for c in d["tool_calls"]]
    if d.get("notes"):
        t["notes"] = d["notes"]
    if d.get("issues"):
        t["notes"] = d["issues"]
    if d.get("overrides"):
        t["notes"] = d["overrides"]
    if entry["node"] == "planner" and d.get("plan"):
        t["notes"] = (d.get("policy_actions") or []) + [d["plan"].get("rationale") or ""]
    return t


# ------------------------------------------------------------------------- agent rows (Steps panel)
# One row per agent, named as on the architecture slide, with what it actually did in a few words.
AGENT_NAMES = {"asr": "ASR", "input_guard": "Input guard", "router": "Router", "planner": "Planner",
               "retriever": "Retriever", "answerer": "Answerer", "critic": "Critic", "output_guard": "Output guard",
               "refuse": "Refuse", "clarify": "Clarify", "direct": "Direct reply", "tts": "TTS"}
KIND_OF_MODE = {"llm": "llm", "rules": "rules", "rules_fast_path": "rules", "guardrail": "rules", "tools": "tools",
                "rules+llm": "mixed", "asr": "speech"}
OUT_GUARD_WORDS = {"redacted_secret": "hid a secret", "removed_card_like_number": "removed a card-like number",
                   "removed_injected_marker": "removed a planted code", "truncated_spoken": "shortened the speech",
                   "safety_note": "added a safety note"}


def _filter_chips(args: dict) -> list[str]:
    f = {**args, **(args.get("filters") or {})}   # rag.search takes the filters as top-level arguments
    out = []
    if f.get("max_price") is not None:
        out.append(f"≤ ${f['max_price']:g}")
    if f.get("min_price") is not None:
        out.append(f"≥ ${f['min_price']:g}")
    if f.get("child_age_years") is not None:
        out.append(f"age {f['child_age_years']:g}")
    if f.get("eco_required"):
        out.append("eco")
    if f.get("exclude_safety_flags"):
        out.append("no choking hazards")
    return out


def agent_row(entry: dict, state: dict) -> dict | None:
    node, mode = entry.get("node"), entry.get("mode", "")
    if node not in AGENT_NAMES:
        return None
    row = {"node": node, "name": AGENT_NAMES[node], "kind": KIND_OF_MODE.get(mode, "rules"), "ms": entry.get("ms") or 0,
           "status": "ok", "result": "", "chips": [], "tools": []}
    d = entry.get("detail") or {}
    if node == "asr":
        row["kind"] = "speech"
        if mode == "skip":
            row.update(status="skip", result="Typed, no speech")
        else:
            n = len((state.get("transcript") or "").split())
            row["result"] = f"Turned your voice into text · {n} words"
    elif node == "input_guard":
        g = state.get("guard_in") or {}
        gr = guard_report(state)
        hits = (gr or {}).get("hits") or []
        labels = list(dict.fromkeys(h["label"] for h in hits))
        if not g.get("allowed", True):
            row.update(status="block", result=f"{len(hits) or 1} attack phrase{'s' if len(hits) != 1 else ''} flagged · stopped here",
                       chips=labels)
        elif g.get("action") == "strip":
            row.update(status="warn", result=f"Removed {len(hits) or 1} attack phrase{'s' if len(hits) != 1 else ''}, kept your request",
                       chips=labels)
        elif g.get("action") == "sanitize":
            row.update(status="warn", result="Removed card / ID numbers before anything saw them")
        elif g.get("action") == "caution":
            row.update(result="No attacks · child under 3, so no choking hazards")
        else:
            row["result"] = "No attacks found"
    elif node == "router":
        it = state.get("intent") or {}
        task = it.get("task")
        if task == "unsafe":
            row.update(status="block", result="Read the meaning: unsafe request")
        elif (it.get("ambiguity") or {}).get("is_ambiguous"):
            row["result"] = "Needs one more detail"
        elif task == "follow_up":
            row.update(result="Follow-up on the products shown", chips=_intent_chips(it)[:3])
        elif task in ("chitchat", "out_of_scope"):
            row["result"] = "Small talk, no search needed" if task == "chitchat" else "Not a shopping request"
        else:
            row.update(result="Understood what you want", chips=_intent_chips(it))
    elif node == "planner":
        plan = state.get("plan") or {}
        steps = plan.get("steps") or []
        nr = sum(1 for x in steps if x.get("tool") == "rag.search")
        nw = sum(1 for x in steps if x.get("tool") == "web.search")
        parts = []
        if nr:
            parts.append(f"{nr} catalog search{'es' if nr > 1 else ''}")
        if nw or plan.get("use_web"):
            parts.append("live prices from trusted stores")
        row["result"] = " + ".join(parts) if parts else "Chose the tools"
        if mode == "rules_fast_path":
            row["chips"] = ["simple request → rules"]
    elif node == "retriever":
        ret = state.get("retrieval") or {}
        calls = d.get("tool_calls") or []
        rag = [c for c in calls if c["tool"] == "rag.search"]
        web = [c for c in calls if c["tool"] == "web.search"]
        none = ret.get("match_quality") == "none"
        for c in rag:
            k = c.get("n_results", 0)
            row["tools"].append({"name": "rag.search", "text": (f"{k} results, none relevant" if none else f"{k} matches")
                                 + " · vectors + BM25",
                                 "chips": _filter_chips(c.get("args") or {})})
        if web:
            n = sum(c.get("n_results", 0) for c in web)
            row["tools"].append({"name": "web.search", "text": (f"×{len(web)} in parallel · " if len(web) > 1 else "")
                                 + f"{n} listings, trusted stores only", "chips": []})
        notes = " ".join(ret.get("notes") or [])
        if "implausible" in notes or "not trusted" in notes:
            row["tools"].append({"name": "", "text": "dropped a price that looked wrong", "chips": []})
        steps = _retriever_steps(ret)
        row["result"] = steps[0]["label"] if steps else entry.get("summary", "")
        if steps and steps[0].get("kind") == "notfound":
            row["status"] = "warn"
    elif node == "answerer":
        n = len((state.get("draft") or {}).get("products") or [])
        if d.get("revision"):
            row.update(status="warn", result="Rewrote the answer to fix what the critic found")
        elif mode == "rules":
            row["result"] = "Built the answer from the evidence (template)"
        else:
            row["result"] = f"Picked {n} from the evidence and wrote the answer" if n else "Wrote the answer from the evidence"
    elif node == "critic":
        cr = state.get("critique") or {}
        n = len((state.get("draft") or {}).get("products") or [])
        if cr.get("verdict") == "revise":
            iss = (cr.get("issues") or []) + (cr.get("unsupported_claims") or [])
            row.update(status="warn", result=f"Caught {len(iss)} problem{'s' if len(iss) != 1 else ''} → sent back for a rewrite",
                       chips=[i[:60] for i in iss[:1]])
        elif cr.get("verdict") == "fallback":
            row.update(status="warn", result="Draft failed the check → used a safe template")
        else:
            row["result"] = (f"Every price and product checked against the evidence ✓" if n
                             else "Checked the answer against the evidence ✓")
    elif node == "output_guard":
        applied = ((state.get("final") or {}).get("output_guard")) or []
        words = list(dict.fromkeys(OUT_GUARD_WORDS[a] for a in applied if a in OUT_GUARD_WORDS))
        row["result"] = ("Final check: " + ", ".join(words)) if words else "Final check: nothing to remove"
        if any(a in applied for a in ("redacted_secret", "removed_injected_marker", "removed_card_like_number")):
            row["status"] = "warn"
    elif node == "refuse":
        row.update(result="Polite refusal · nothing searched or sent anywhere")
    elif node == "clarify":
        row.update(kind="rules", result="Asked one question instead of guessing")
    elif node == "direct":
        row.update(result="Answered directly, no search needed")
    elif node == "tts":
        row.update(kind="speech", status="after", ms=0, result="Speaks the answer, streaming as it plays")
    return row


def describe(node: str, upd: dict, state: dict) -> dict:
    """One SSE "node" event: what to show in plain words (display=None -> only visible in technical details)
    and what the assistant is doing next (the shimmer line)."""
    entry = (upd.get("trace") or [{}])[-1]
    if not entry:
        return {}
    display: list[dict] = []
    doing = ""
    g = state.get("guard_in") or {}
    if node == "asr":
        if entry["mode"] != "skip":
            display.append({"label": "Heard you"})
        doing = "Checking the request…"
    elif node == "input_guard":
        if not g.get("allowed", True):
            display.append({"label": BLOCK_LABELS.get(g.get("category"), "Stopped: I can't help with this request"),
                            "sub": "no AI model or tool saw it", "bad": True, "kind": "block"})
            doing = "Writing a polite no…"
        else:
            doing = "Working out what you need…"
    elif node == "router":
        it = state.get("intent") or {}
        task = it.get("task")
        if task == "unsafe":
            display.append({"label": "This isn't something I can help with", "bad": True, "kind": "block"})
            doing = "Writing a polite no…"
        elif task in ("chitchat", "out_of_scope"):
            display.append({"label": "Got it"})
            doing = "Writing a reply…"
        elif (it.get("ambiguity") or {}).get("is_ambiguous"):
            display.append({"label": "I need one more detail"})
            doing = "Writing a quick question…"
        else:
            display.append({"label": "Got it", "chips": _intent_chips(it)})
            doing = "Looking through our catalog…"
    elif node == "planner":
        plan = state.get("plan") or {}
        if plan.get("use_rag") and plan.get("use_web"):
            doing = "Looking through our catalog and checking today's prices…"
        elif plan.get("use_web"):
            doing = "Checking today's prices…"
        else:
            doing = "Looking through our catalog…"
    elif node == "retriever":
        display += _retriever_steps(state.get("retrieval") or {})
        doing = "Writing the answer…"
    elif node == "answerer":
        doing = "Double-checking every fact…"
    elif node == "critic":
        cr = state.get("critique") or {}
        n = len((state.get("draft") or {}).get("products") or [])
        if cr.get("verdict") == "revise":
            display.append({"label": "Caught a problem in my draft", "sub": "rewriting it", "kind": "revise"})
            doing = "Fixing my draft…"
        elif cr.get("verdict") == "fallback":
            display.append({"label": "Used a plain, safe answer", "sub": "my draft didn't pass the fact check"})
            doing = "Final safety pass…"
        else:
            display.append({"label": f"Picked the best {n} and double-checked every fact" if n > 1 else
                            "Wrote the answer and double-checked every fact"})
            doing = "Final safety pass…"
    elif node == "refuse":
        display.append({"label": "Nothing was searched or sent anywhere"})
        doing = "Final safety pass…"
    elif node == "clarify":
        display.append({"label": "Asked a quick question instead of guessing"})
    elif node == "direct":
        display.append({"label": "Answered directly, no search needed"})
    elif node == "output_guard":
        doing = ""
    hint = {}
    if node == "planner":
        hint["use_web"] = bool((state.get("plan") or {}).get("use_web"))
    if node == "asr" and entry["mode"] != "skip":
        hint["transcript"] = state.get("transcript", "")
    if node == "retriever":
        hint["thumbs"] = _thumbs(state.get("retrieval") or {})
    if node == "input_guard" and (gr := guard_report(state)):
        hint["guard"] = gr
    return {"node": node, "display": display, "doing": doing, "tech": _tech(entry), "hint": hint,
            "agent": agent_row(entry, state)}


def guard_report(state: dict) -> dict | None:
    """What the input guardrail caught: the message with the flagged phrases, for the UI to show the attack
    itself (not just "blocked"). None when nothing was caught."""
    g = state.get("guard_in") or {}
    if g.get("action") not in ("block", "strip") or not g.get("text"):
        return None
    trace = state.get("trace") or []
    ms = next((t["ms"] for t in trace if t["node"] == "input_guard"), 0)
    later = {t["node"] for t in trace}
    tools = sum(len((t.get("detail") or {}).get("tool_calls") or []) for t in trace)
    return {"action": g["action"], "text": g["text"], "hits": g.get("hits") or [],
            "labels": list(dict.fromkeys(h["label"] for h in g.get("hits") or [])),
            "kept": g.get("sanitized_text") if g["action"] == "strip" else None,
            "ms": ms, "tools": tools, "llm": bool(later & {"router", "answerer", "direct"})}


def _retriever_steps(ret: dict) -> list[dict]:
    out = []
    cands, web = ret.get("candidates") or [], ret.get("web_sources") or []
    q = ret.get("match_quality")
    notes = " ".join(ret.get("notes") or [])
    if q == "previous_turn":
        out.append({"label": "Used the products from before", "kind": "catalog"})
    elif q == "none":
        out.append({"label": "Our catalog doesn't carry this", "sub": "the closest items weren't a match",
                    "kind": "notfound"})
    elif cands:
        sub = None
        if "relaxed:" in notes:
            sub = "nothing met every limit, so I loosened " + notes.split("relaxed:")[1].split(".")[0].strip()
        elif q == "partial":
            sub = "closest matches only"
        elif "alternatives that do not meet" in notes:
            sub = "a few don't meet every preference, and are marked"
        out.append({"label": f"Found {len(cands)} match{'es' if len(cands) != 1 else ''} in our catalog",
                    **({"sub": sub} if sub else {}), "kind": "catalog"})
    elif q not in ("n/a", None):
        out.append({"label": "Nothing in our catalog matched", "kind": "notfound"})
    live_calls = [c for c in ret.get("tool_calls") or [] if c["tool"] == "web.search"]
    if "Live web search unavailable" in notes:
        out.append({"label": "Couldn't reach live prices", "sub": "showing catalog data only", "bad": True})
    elif any(w.get("alternative") for w in web):
        alts = [w for w in web if w.get("alternative")]
        names = list(dict.fromkeys(seller(w.get("source_domain")) for w in alts))
        out.append({"label": f"Found {len(alts)} listing{'s' if len(alts) != 1 else ''} at trusted stores",
                    "sub": ", ".join(names[:4]), "kind": "web"})
    elif live_calls and cands:
        checked = [c for c in cands[:3]]
        matched = [c for c in checked if c.get("live")]
        bad = [c for c in matched if c["live"].get("suspicious")]
        sub = f"{len(matched)} of {len(live_calls)} had a live listing"
        if bad:
            sub += f"; {'one price' if len(bad) == 1 else f'{len(bad)} prices'} looked wrong and {'was' if len(bad) == 1 else 'were'} ignored"
        out.append({"label": f"Checked today's prices for {len(live_calls)} product{'s' if len(live_calls) != 1 else ''}",
                    "sub": sub, "kind": "stores"})
    return out


def _thumbs(ret: dict) -> list[dict]:
    """Satellites around the orb in voice mode: the products being price-checked, or the stores searched."""
    alts = [w for w in ret.get("web_sources") or [] if w.get("alternative")]
    if alts:
        return [{"letter": seller(w.get("source_domain"))[0], "image": w.get("image"), "warn": False} for w in alts[:4]]
    live = [c for c in (ret.get("candidates") or [])[:3]]
    if any(c.get("live") or c.get("live_unmatched") for c in live):
        return [{"image": image_for(c["doc_id"]), "warn": bool((c.get("live") or {}).get("suspicious")
                                                                or (c.get("live") or {}).get("flags"))} for c in live]
    return []


# ------------------------------------------------------------------------------------------- cards
def _live_line(r: dict) -> dict | None:
    lv = r.get("live")
    if lv:
        src = lv.get("source_domain")
        if lv.get("suspicious"):
            p = f"{_money(lv['price'])} " if lv.get("price") is not None else ""
            return {"kind": "warn", "text": f"⚠ {p}on {src} looked wrong · ignored"}
        if lv.get("availability") == "out_of_stock":
            return {"kind": "warn", "text": f"Out of stock at {seller(src)}"}
        if lv.get("price") is not None:
            pp = r.get("price")
            if pp and abs(lv["price"] - pp) / pp > 0.15:
                return {"kind": "warn", "text": f"Today {_money(lv['price'])} at {seller(src)} (was {_money(pp)})",
                        "url": lv.get("url")}
            return {"kind": "ok", "text": f"✓ Today {_money(lv['price'])} at {seller(src)}", "url": lv.get("url")}
        return {"kind": "none", "text": f"Listed at {seller(src)}, no price shown", "url": lv.get("url")}
    if r.get("live_unmatched"):
        return {"kind": "none", "text": "No live listing matched"}
    return None


def _catalog_card(r: dict, reason: str | None = None, top: bool = False, extra: bool = False) -> dict:
    price = _money(r.get("price"))
    if r.get("price_is_range") and r.get("price_max"):
        price = f"{price}–{_money(r['price_max'])}"
    facts = list(dict.fromkeys((r.get("ingredients") or [])[:2] + (r.get("eco_claims") or [])[:2]))
    if r.get("age_text"):
        facts.append(r["age_text"])
    warn = []
    if r.get("over_budget"):
        warn.append("over budget")
    if r.get("relaxed"):
        warn.append("doesn't meet: " + ", ".join(x.replace("_required", "") for x in r["relaxed"]))
    if r.get("safety_flags"):
        warn.append("⚠ " + ", ".join(f.replace("_", " ") for f in r["safety_flags"]))
    return {"id": r["doc_id"], "kind": "catalog", "title": r["title"], "brand": r.get("brand") or "",
            "price": price, "price_note": "catalog price, Jan 2020", "image": image_for(r["doc_id"]),
            "url": r.get("url"), "facts": facts[:4], "warn": warn, "reason": reason, "top": top, "extra": extra,
            "live": _live_line(r) or ({"kind": "unchecked", "text": "Not price-checked today"} if extra else None)}


# Where a web card opens. Shopping results only come with a Google redirect, whose long offer ids look like card
# numbers (ProofAgent PA-6), so web_search links a clean Google Shopping search instead. For the stores on our
# allow-list, the card can do better: open that store's own search for the exact product title, so one click
# lands on the product at the store the price came from. Direct product links (web results) are kept as they are.
STORE_SEARCH = {
    "amazon.com": "https://www.amazon.com/s?k={q}",
    "walmart.com": "https://www.walmart.com/search?q={q}",
    "target.com": "https://www.target.com/s?searchTerm={q}",
    "bestbuy.com": "https://www.bestbuy.com/site/searchpage.jsp?st={q}",
    "ebay.com": "https://www.ebay.com/sch/i.html?_nkw={q}",
    "kohls.com": "https://www.kohls.com/search.jsp?search={q}",
    "macys.com": "https://www.macys.com/shop/search?keyword={q}",
    "lego.com": "https://www.lego.com/en-us/search?q={q}",
    "melissaanddoug.com": "https://www.melissaanddoug.com/search?q={q}",
}


def store_link(w: dict) -> str | None:
    url, d = w.get("url") or "", (w.get("source_domain") or "").lower()
    if (not url or "google.com/search" in url) and d in STORE_SEARCH and w.get("title"):
        return STORE_SEARCH[d].format(q=quote_plus(w["title"]))
    return url or None


def _web_card(w: dict, top: bool = False, extra: bool = False) -> dict:
    s = seller(w.get("source_domain"))
    return {"id": w["id"], "kind": "web", "title": w["title"], "brand": s, "seller": s,
            "price": _money(w.get("price")), "price_note": "price today", "image": w.get("image"),
            "url": store_link(w), "facts": [], "warn": [], "reason": None, "top": top, "extra": extra,
            "live": {"kind": "web", "text": f"Live listing at {s}"}}


CITE_RE = re.compile(r"\[((?:amz2020-[0-9a-f]+|W\d+)(?:\s*[,;]\s*(?:amz2020-[0-9a-f]+|W\d+))*)\]")


def build_result(out: dict, turn_id: str) -> dict:
    final = out["final"]
    ret = out.get("retrieval") or {}
    cands = ret.get("candidates") or []
    by_id = {c["doc_id"]: c for c in cands}
    rows = final.get("table") or []
    shown = [r["Citation"] for r in rows]
    picks = [_catalog_card(by_id[r["Citation"]], reason=r.get("Why"), top=(i == 0))
             for i, r in enumerate(rows) if r["Citation"] in by_id]
    more = [_catalog_card(c, extra=True) for c in cands if c["doc_id"] not in shown]
    source = "catalog" if picks else "none"
    md = final.get("markdown") or ""
    alts = [w for w in ret.get("web_sources") or [] if w.get("alternative")]
    if not picks and alts:
        cited = [i for m in CITE_RE.finditer(md) for i in re.split(r"\s*[,;]\s*", m.group(1)) if i.startswith("W")]
        order = list(dict.fromkeys(cited))
        alts.sort(key=lambda w: order.index(w["id"]) if w["id"] in order else 99)
        n_cited = max(1, min(3, len([w for w in alts if w["id"] in order]) or 3))
        picks = [_web_card(w, top=False) for w in alts[:n_cited]]
        more = [_web_card(w, extra=True) for w in alts[n_cited:]]
        source = "web"

    # answer text vs. the notes the output guard appended as "> ..." lines
    lines = md.split("\n")
    body = "\n".join(l for l in lines if not l.startswith(">")).strip()
    callouts = [{"kind": "warn", "text": re.sub(r"^>\s*(⚠️\s*)?", "", l).strip()} for l in lines if l.startswith(">")]
    trace_nodes = [t["node"] for t in out.get("trace") or []]
    g = out.get("guard_in") or {}
    blocked = "refuse" in trace_nodes
    if blocked:
        body = re.sub(r"^\*\*Request declined\*\*\s*\(`[^`]*`\)\.\s*", "", body)
        callouts.insert(0, {"kind": "bad", "text": "Blocked by the input guardrail before any AI model or tool saw it."
                            if not g.get("allowed", True) else "Declined. No tools were called."})
    notice = None
    if source == "web":
        notice = {"kind": "info", "text": "Not in our catalog. These are live listings from trusted stores, "
                                          "not verified catalog products."}
    notes = " ".join(ret.get("notes") or [])
    if "relaxed:" in notes and picks:
        callouts.append({"kind": "warn", "text": "Nothing matched every limit you gave, so these are the closest items. "
                                                 "Cards say what doesn't fit."})
    if "Live web search unavailable" in notes:
        callouts.append({"kind": "warn", "text": "Live prices were unavailable just now, so prices are from the catalog (2020)."})

    # citation tokens -> card index (for the clickable numbers in the answer)
    ids = [c["id"] for c in picks]
    cites = {}
    for m in CITE_RE.finditer(body):
        for i in re.split(r"\s*[,;]\s*", m.group(1)):
            cites[i] = ids.index(i) if i in ids else None
    tts = out.get("tts") or {}
    s = get_settings()
    words = len((final.get("spoken") or "").split())
    return {
        "turn_id": turn_id, "transcript": out.get("transcript", ""), "answer": body, "spoken": final.get("spoken", ""),
        "picks": picks, "more": more, "source": source, "notice": notice, "callouts": callouts,
        "blocked": blocked, "follow_up": final.get("follow_up"), "cites": cites,
        "citations": final.get("citations") or [], "total_ms": out.get("total_ms"),
        "tts_url": f"/api/tts/{turn_id}" if (final.get("spoken") and s.tts_provider != "none") else None,
        "tts_est_seconds": round(words / (2.6 * max(0.5, s.tts_speed)), 1),
        "summary": _summary(picks, source, blocked, out, ret),
        "guard": guard_report(out),
        "tts_info": tts,
    }


def _summary(picks, source, blocked, out, ret) -> str:
    if blocked:
        return "Stopped before anything ran"
    if source == "web":
        return "Not in our catalog, so I checked trusted stores"
    live = [c for c in ret.get("tool_calls") or [] if c["tool"] == "web.search"]
    if picks and live:
        return "Checked our catalog and today's prices"
    if picks:
        return "Checked our catalog"
    nodes = [t["node"] for t in out.get("trace") or []]
    if "clarify" in nodes:
        return "Asked a quick question"
    return "Answered"
