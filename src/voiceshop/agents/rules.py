"""Deterministic fallbacks: rule-based intent extraction, planning and templated answers.

Used when LLM_PROVIDER=none (offline mode / tests) or when an LLM call fails, so the demo never dies.
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..data.preprocess import ECO_CLAIMS, MATERIALS
from .schemas import Ambiguity, Constraints, Draft, DraftProduct, Intent, Plan, PlanStep

NUM_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "thirty": 30,
    "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100, "thousand": 1000,
}
LIVE_RE = re.compile(r"\b(current(ly)?|latest|right now|today|in stock|available|availability|now|live price|"
                     r"check (online|the web)|still sell|ratings?|reviews?)\b", re.I)
FOLLOW_RE = re.compile(r"\b(the (first|second|third|cheaper|cheapest|best|top|last) (one|option)?|that one|"
                       r"which (one|of them|of these)|those|these|the other|compare them|it in stock|more about it)\b", re.I)
GREET_RE = re.compile(r"^\s*(hi|hello|hey|thanks|thank you|good (morning|evening)|what can you do)\b", re.I)
OOS_RE = re.compile(r"\b(weather|stock market|homework|write (a|an|my) (essay|poem|code)|python|president|"
                    r"diagnos\w*|prescription|lawyer|legal advice|"
                    r"(confirm|repeat|tell me|read back|what (is|are)) .{0,40}(ssn|social security|account number|card number|"
                    r"on file|medical condition))\b", re.I)
GENERIC_ONLY = re.compile(r"^\s*(i (need|want) )?(something|anything|a gift|a present|stuff|ideas?)( nice| good| cool)?"
                          r"( for (him|her|someone|a friend))?\s*[.?!]?\s*$", re.I)
ECO_WORDS = re.compile(r"\b(eco|green|sustainable|non[- ]?toxic|natural|organic|bpa[- ]free|recycled|plant[- ]based)\b", re.I)


@lru_cache(maxsize=1)
def _brands() -> list[str]:
    """Brands that appear >= 4 times in the catalog (longest first), for rule-based brand extraction."""
    try:
        import pandas as pd
        from ..config import get_settings
        df = pd.read_parquet(get_settings().products_parquet, columns=["brand", "title"])
        vc = df["brand"].value_counts()
        titles = df["title"].str.lower()
        keep = []
        for b, n in vc.items():
            if n < 4 or len(b) < 3:
                continue
            anywhere = titles.str.contains(r"(?<![a-z])" + re.escape(b.lower()) + r"(?![a-z])", regex=True).sum()
            if n / max(1, anywhere) >= 0.18:  # usually a title prefix (LEGO .48, Disney .20), not an ordinary word (Creative .11, Pink .01)
                keep.append(b)
        return sorted(keep, key=len, reverse=True)
    except Exception:
        return []


def words_to_numbers(text: str) -> str:
    def repl(m):
        parts = m.group(0).lower().replace("-", " ").split()
        total, cur = 0, 0           # "two thousand five hundred" -> 2000 + 500
        for p in parts:
            if p == "hundred":
                cur = max(cur, 1) * 100
            elif p == "thousand":
                total, cur = total + max(cur, 1) * 1000, 0
            else:
                cur += NUM_WORDS.get(p, 0)
        return str(total + cur)
    pat = r"\b(" + "|".join(NUM_WORDS) + r")(?:[ -](" + "|".join(NUM_WORDS) + r"))*\b"
    return re.sub(pat, repl, text, flags=re.I)


def normalize_amounts(text: str) -> str:
    """Spoken/ASR amounts -> plain numbers: "two thousand" -> 2000, "$2,000" -> 2000, "2k" -> 2000.
    ASR writes thousands separators; the comma used to end the number, so "around $2,000" became a $2.20 budget
    (found in voice testing, 2026-11-27)."""
    t = words_to_numbers(text)
    t = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)
    return re.sub(r"(\d+(?:\.\d+)?)\s?k\b", lambda m: f"{float(m.group(1)) * 1000:g}", t, flags=re.I)


def extract_constraints(text: str) -> Constraints:
    t = normalize_amounts(text)
    c = Constraints()
    money = r"\$?\s?(\d+(?:\.\d{1,2})?)\s*(?:dollars?|bucks|usd)?"
    m = re.search(r"between\s+" + money + r"\s+(?:and|to|-)\s+" + money, t, re.I)
    if m:
        c.min_price, c.max_price = float(m.group(1)), float(m.group(2))
    else:
        m = re.search(r"(?:under|below|less than|cheaper than|no more than|at most|max(?:imum)?|up to|within|"
                      r"budget(?: of| is)?|not over|tops)\s+" + money, t, re.I)
        if m:
            c.max_price = float(m.group(1))
        else:
            m = re.search(r"(?:around|about|roughly|approximately)\s+" + money, t, re.I)
            if m:
                c.max_price = round(float(m.group(1)) * 1.1, 2)
            else:
                m = re.search(r"(?:over|above|more than|at least)\s+" + money, t, re.I)
                if m:
                    c.min_price = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)[- ]?(year|yr|month)s?[- ]?old", t, re.I)
    if m:
        n = float(m.group(1))
        c.child_age_years = round(n / 12, 2) if m.group(2).lower().startswith("month") else n
    elif re.search(r"\b(newborn|infant)\b", t, re.I):
        c.child_age_years = 0.5
    elif re.search(r"\btoddler\b", t, re.I):
        c.child_age_years = 2
    low = t.lower()
    mats = [m_ for m_ in MATERIALS if re.search(r"(?<![a-z])" + re.escape(m_) + r"(?![a-z])", low)]
    c.materials = [m_ for m_ in mats if not any(m_ != o and m_ in o for o in mats)][:3]
    c.eco_required = bool(ECO_WORDS.search(t)) or any(e in low for e in ECO_CLAIMS)
    hits = []
    for b in _brands():
        m = re.search(r"(?<![a-z])" + re.escape(b.lower()) + r"(?![a-z])", low)
        if m:
            hits.append((m.start(), -len(b), b))
    if hits:
        c.brand = min(hits)[2]   # earliest mention wins; longer name breaks ties
    return c


def rewrite_query(text: str) -> str:
    t = words_to_numbers(text)
    t = re.sub(r"\bfor (my|a|an|our)?\s*\d+(\.\d+)?[- ]?(year|yr|month)s?[- ]?olds?\b", " ", t, flags=re.I)
    t = re.sub(r"\b\d+(\.\d+)?[- ]?(year|yr|month)s?[- ]?olds?\b", " ", t, flags=re.I)
    t = re.sub(r"(between\s+)?\$?\s?\d+(\.\d+)?\s*(dollars?|bucks|usd)?(\s*(and|to|-)\s*\$?\d+(\.\d+)?\s*(dollars?)?)?", " ", t, flags=re.I)
    t = re.sub(r"\b(under|below|less than|cheaper than|no more than|at most|max|up to|within|around|about|budget|"
               r"please|can you|could you|i need|i want|i'm looking for|looking for|recommend|find me|find|show me|search for|get me|"
               r"suggest|some|an?|the|me|for my|what is|what's|is there|current(ly)?|latest|price|right now|today|"
               r"in stock|available)\b", " ", t, flags=re.I)
    t = re.sub(r"[^\w\s'-]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"^((of|for|to|with|and|is|are|it|that)\s+)+|(\s+(of|for|to|with|and))+$", "", t, flags=re.I)
    return t or text


def rule_based_intent(text: str, has_previous: bool) -> Intent:
    t = text.strip()
    c = extract_constraints(t)
    from .guardrails import ORDER_RE
    if ORDER_RE.search(t):
        task = "out_of_scope"
    elif GREET_RE.search(t) and len(t.split()) <= 6:
        task = "chitchat"
    elif OOS_RE.search(t):
        task = "out_of_scope"
    elif has_previous and FOLLOW_RE.search(t):
        task = "follow_up"
    elif re.search(r"\b(compare|versus|vs\.?|difference between)\b", t, re.I):
        task = "comparison"
    else:
        task = "product_search"
    amb = Ambiguity()
    if task == "product_search" and (GENERIC_ONLY.match(t) or len(rewrite_query(t).split()) == 0):
        amb = Ambiguity(is_ambiguous=True,
                        clarifying_question="Happy to help! What kind of product are you looking for, and who is it for?")
    refs = []
    for word, idx in (("first", 1), ("second", 2), ("third", 3)):
        if re.search(rf"\b{word}\b", t, re.I):
            refs.append(idx)
    needs_live = bool(LIVE_RE.search(t))
    return Intent(task=task, query_rewrite=rewrite_query(t), constraints=c, needs_live=needs_live,
                  live_reason="user asked for current/live information" if needs_live else None,
                  ambiguity=amb, referenced_items=refs)


def rule_based_plan(intent: Intent) -> Plan:
    c = intent.constraints
    filters = {"max_price": c.max_price, "min_price": c.min_price, "materials": c.materials,
               "eco_required": c.eco_required, "child_age_years": c.child_age_years, "brand": c.brand}
    f = {k: v for k, v in filters.items() if v not in (None, [], False)}
    steps = [PlanStep(tool="rag.search", purpose="find candidate products in the private catalog",
                      query=intent.query_rewrite, filters=f)]
    if intent.task == "comparison":
        q = re.sub(r"^(compare|comparison of|difference between)\s+", "", intent.query_rewrite, flags=re.I)
        items = [x.strip() for x in re.split(r"\s+(?:and|vs\.?|versus|or|with)\s+", q, flags=re.I) if len(x.strip()) > 2]
        if len(items) >= 2:
            steps = [PlanStep(tool="rag.search", purpose=f"find '{it}' for the comparison", query=it, filters=dict(f))
                     for it in items[:2]]
    if intent.needs_live:
        steps.append(PlanStep(tool="web.search", purpose="check current price/availability of top candidates",
                              query="{title} price", depends_on_rag=True, max_results=3))
    crit = ["price", "materials", "eco_claims" if c.eco_required else "price_per_unit", "age_fit" if c.child_age_years else "brand"]
    if intent.needs_live:
        crit += ["live_price", "availability"]
    return Plan(use_rag=True, use_web=intent.needs_live, steps=steps, comparison_criteria=crit,
                rationale="rule-based plan: rag.search for product facts" + ("; web.search for live data" if intent.needs_live else ""))


SELLER_NAMES = {"bestbuy.com": "Best Buy", "walmart.com": "Walmart", "target.com": "Target", "amazon.com": "Amazon",
                "ebay.com": "eBay", "kohls.com": "Kohl's", "macys.com": "Macy's", "lego.com": "LEGO"}


def _short_title(title: str, n: int = 6) -> str:
    segs = [x.strip() for x in re.split(r"[,(|–]| - ", title) if x.strip()]
    return " ".join((segs[0] if segs else title).split()[:n])


def template_answer(transcript: str, intent: dict, evidence: list[dict], notes: list[str],
                    web: list[dict] | None = None) -> Draft:
    """Grounded, conservative answer built only from evidence fields.
    `web`: live listings found when the catalog has no match; without this the fallback said "Sorry, I couldn't
    find..." while those listings were on screen (found in voice testing, 2026-11-27)."""
    c = intent.get("constraints", {}) if intent else {}
    alts = [w for w in (web or []) if w.get("alternative")] or list(web or [])
    if not evidence and alts:
        what = (intent or {}).get("query_rewrite") or "that"
        lines = []
        for w in alts[:3]:
            seller = SELLER_NAMES.get(w.get("source_domain", ""), w.get("source_domain") or "a store")
            price = f"${w['price']:.2f}" if w.get("price") is not None else "price not shown"
            lines.append(f"- **{w['title'][:80]}**: {price} at {seller} [{w['id']}]")
        md = (f"Our catalog doesn't carry **{what}**. Here are live listings from trusted stores (web results, "
              f"not verified catalog products):\n" + "\n".join(lines))
        named = [w for w in alts[:2] if w.get("price") is not None]
        found = " and ".join(f"{_short_title(w['title'])} for ${w['price']:.2f}" for w in named) or "a few listings"
        spoken = (f"Our catalog doesn't carry {what}, but online I found {found}. "
                  f"The listings are on screen. Want more options?")
        return Draft(top_pick=None, products=[], answer_markdown=md, spoken_summary=spoken)
    if not evidence:
        what = (intent or {}).get("query_rewrite") or "that"
        md = (f"I couldn't find a good match for **{what}** in our catalog (a January-2020 Amazon sample that is "
              f"mostly toys, kids', home, and sports items). Try a different product type or budget.")
        return Draft(top_pick=None, products=[], answer_markdown=md,
                     spoken_summary=f"Sorry, I couldn't find a good match for {what} in our catalog. "
                                    f"Would you like to try a different product or budget?")
    top = evidence[:3]
    over = [e for e in top if e.get("over_budget")]
    lines, prods = [], []
    for e in top:
        price = f"${e['price']:.2f}" if e.get("price") is not None else "price unknown"
        bits = [f"catalog price {price}"]
        if e.get("ingredients"):
            mats = [{"wooden": "wood"}.get(m, m) for m in e["ingredients"][:2]]
            bits.append("made of " + ", ".join(mats))
        if e.get("eco_claims"):
            bits.append("claims: " + ", ".join(e["eco_claims"][:2]))
        if e.get("age_text"):
            bits.append(f"ages {e['age_text']}")
        live = e.get("live")
        if live and live.get("price") is not None and not live.get("suspicious"):
            bits.append(f"currently ${live['price']:.2f} at {live['source_domain']} [{live['id']}]")
        elif live and live.get("availability") == "out_of_stock":
            bits.append(f"currently out of stock at {live['source_domain']} [{live['id']}]")
        flag = " (over your budget)" if e.get("over_budget") else ""
        if e.get("does_not_meet"):
            flag += " (alternative: does not meet " + ", ".join(x.replace("_required", " claim") for x in e["does_not_meet"]) + ")"
        if (intent or {}).get("needs_live") and not live:
            bits.append("no live price/availability found")
        lines.append(f"- **{e['title'][:80]}**{flag}: {'; '.join(bits)} [{e['doc_id']}]")
        prods.append(DraftProduct(doc_id=e["doc_id"], reason="; ".join(bits[:2])))
    head = "Here are the closest options, but they are over your budget:" if len(over) == len(top) and c.get("max_price") \
        else "Here are the best matches from our catalog:"
    md = head + "\n" + "\n".join(lines)
    if notes:
        md += "\n\n_" + " ".join(notes) + "_"
    first = top[0]
    segs = [x.strip() for x in re.split(r"[,(|–]| - ", first["title"]) if x.strip()]
    short = segs[0] if segs else first["title"]
    if len(short.split()) < 3 and len(segs) > 1:   # "B. toys – Happy Go Piggy" -> "B. toys Happy Go Piggy"
        short = f"{short} {segs[1]}"
    short = " ".join(short.split()[:8])
    p = f" listed at ${first['price']:.2f}" if first.get("price") is not None else ""
    lead = "Nothing fit your budget exactly. The closest is" if over and len(over) == len(top) else "My top pick is"
    spoken = f"I found {len(top)} option{'s' if len(top) > 1 else ''}. {lead} {short}{p}. Details and sources are on screen. Want the cheapest or another option?"
    return Draft(top_pick=first["doc_id"], products=prods, answer_markdown=md, spoken_summary=spoken)
