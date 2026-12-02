"""Clean the raw Amazon Product Dataset 2020 CSV into data/processed/products.parquet.

Raw-data realities this script handles (see docs/data.md):
  * Brand Name / Asin / Ingredients / Stock columns are 100% empty in the 2020 sample.
    -> ASIN is recovered from "Product Specification"; brand is inferred from the title
       (frequent title prefixes) or "From <Brand>" phrases; materials are keyword-extracted.
  * Selling Price contains ranges ("$14.99 - $42.34"), split cents ("$ 19 99"), CSS junk,
    or the literal "Total price:". We parse the lowest valid price and keep the range.
  * No ratings or reviews exist in this dataset -> rating stays null and is NEVER invented;
    the agent may fetch live ratings via web.search and labels them as live data.

Usage:  python -m voiceshop.data.preprocess
"""
from __future__ import annotations

import re
from collections import Counter

import numpy as np
import pandas as pd

from ..config import get_settings

BOILERPLATE = [
    "Make sure this fits by entering your model number.",
    "Go to your orders and start the return Select the ship method Ship it!",
    "show up to 2 reviews by default",
    "View shipping rates and policies",
]

MATERIALS = [
    "stainless steel", "steel", "aluminum", "metal", "iron", "wood", "wooden", "bamboo", "plastic",
    "abs plastic", "silicone", "rubber", "foam", "eva foam", "cotton", "organic cotton", "polyester",
    "plush", "felt", "fleece", "nylon", "canvas", "leather", "faux leather", "vinyl", "glass",
    "ceramic", "porcelain", "paper", "cardboard", "latex", "resin", "acrylic", "microfiber",
    "spandex", "wool", "linen", "satin", "velvet", "pvc", "polypropylene", "die-cast", "diecast",
]
ECO_CLAIMS = [
    "eco-friendly", "eco friendly", "non-toxic", "nontoxic", "bpa-free", "bpa free", "recycled",
    "recyclable", "organic", "sustainable", "biodegradable", "plant-based", "natural wood",
    "fsc", "phthalate-free", "phthalate free", "lead-free", "lead free", "water-based", "compostable",
]
SAFETY_PATTERNS = {
    "choking_hazard": r"choking hazard|small parts",
    "not_under_3": r"not (suitable |intended )?for children under (3|three)|under 3 years",
    "battery": r"\bbatter(y|ies)\b|button cell",
    "magnets": r"\bmagnet",
    "adult_supervision": r"adult supervision",
}
GENERIC_FIRST_WORDS = {
    "the", "a", "an", "set", "kids", "kid", "baby", "toddler", "girls", "boys", "new", "mini",
    "large", "small", "big", "pack", "lot", "pcs", "piece", "premium", "deluxe", "classic",
    "wooden", "plush", "toy", "toys", "party", "halloween", "christmas", "adult", "womens", "mens",
    "women's", "men's", "funny", "cute", "personalized", "custom", "educational", "dinosaur", "unicorn",
}


def _clean_text(s) -> str:
    if not isinstance(s, str):
        return ""
    for b in BOILERPLATE:
        s = s.replace(b, " ")
    s = re.sub(r"#\w+[^}]*\}", " ", s)  # css fragments
    s = re.sub(r"\s*\|\s*\|\s*", " | ", s)
    s = re.sub(r"\s+", " ", s).strip(" |")
    return s


def parse_price(raw) -> tuple[float | None, float | None]:
    """Return (price_min, price_max) in USD, or (None, None) if unparseable."""
    if not isinstance(raw, str):
        return None, None
    s = raw.strip()
    m = re.match(r"^\$\s?(\d[\d,]*)\s+(\d{2})\b", s)  # "$ 19 99 ..." -> 19.99
    if m:
        v = float(m.group(1).replace(",", "") + "." + m.group(2))
        return v, v
    vals = [float(x.replace(",", "")) for x in re.findall(r"\$\s?(\d[\d,]*\.\d{2})", s)]
    if not vals:
        m = re.match(r"^\$\s?(\d[\d,]*)$", s)
        if m:
            v = float(m.group(1).replace(",", ""))
            return v, v
        return None, None
    if " - " in s and len(vals) >= 2:
        return min(vals[:2]), max(vals[:2])
    return vals[0], vals[0]


def parse_specs(spec) -> dict:
    out: dict = {}
    if not isinstance(spec, str):
        return out
    for part in spec.split("|"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip().lower()] = v.strip()
    return out


def parse_age(spec: dict) -> tuple[float | None, str]:
    raw = spec.get("manufacturerrecommendedage", "")
    if not raw:
        return None, ""
    m = re.match(r"(\d+)(?:\s*-\s*\d+)?\s*(months?|years?)", raw)
    if not m:
        return None, raw
    n = float(m.group(1))
    years = n / 12 if m.group(2).startswith("month") else n
    pretty = re.sub(r"(\d)([a-z])", r"\1 \2", raw).replace("andup", " and up")
    return round(years, 2), pretty


def parse_pack(text: str) -> int | None:
    m = re.search(r"(?:pack of|set of|box of|lot of)\s*(\d{1,4})|(\d{1,4})\s*(?:-|\s)?(?:pack|count|ct|pcs|pieces|piece)\b",
                  text, re.I)
    if not m:
        return None
    n = int(m.group(1) or m.group(2))
    return n if 1 < n <= 2000 else None


def parse_ounces(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:fl\.?\s*)?(?:oz|ounces?)\b", text, re.I)
    if m:
        v = float(m.group(1))
        return v if 0 < v < 2000 else None
    return None


def find_terms(text: str, vocab: list[str]) -> list[str]:
    t = text.lower()
    hits = []
    for term in sorted(vocab, key=len, reverse=True):
        if re.search(r"(?<![a-z])" + re.escape(term) + r"(?![a-z])", t):
            if not any(term in h for h in hits):  # keep "stainless steel", drop "steel"
                hits.append(term)
    return hits


MATERIAL_CONTEXT = re.compile(r"made (of|from|with)|material|construct|crafted|solid|durable|premium|real |natural|"
                              r"fabric|built|frame|body|cover|shell|finish|sturdy|high[- ]quality|100%|genuine|"
                              r"plush|soft|filled|stuffed|non[- ]toxic", re.I)


def extract_materials(title: str, features: list[str]) -> list[str]:
    """Materials from the title, or from feature bullets where the term appears in a material context
    (e.g. 'made of solid wood'), to avoid false hits like an accessory 'glass' in a LEGO parts list."""
    found = find_terms(title, MATERIALS)
    for f in features:
        for term in find_terms(f, MATERIALS):
            pos = f.lower().find(term)
            window = f[max(0, pos - 40): pos + len(term) + 40]
            if MATERIAL_CONTEXT.search(window) and not any(term in h for h in found):
                found.append(term)
    return found[:6]


def _norm_words(title: str) -> list[str]:
    return re.sub(r"[^\w&'\-\. ]", " ", title).split()


def build_brand_lexicon(titles: pd.Series, min_count: int = 3) -> Counter:
    c: Counter = Counter()
    for t in titles:
        w = _norm_words(t)
        for n in (1, 2, 3):
            if len(w) >= n:
                c[" ".join(w[:n])] += 1
    return Counter({k: v for k, v in c.items() if v >= min_count})


def infer_brand(title: str, about: str, lex: Counter) -> tuple[str, str]:
    m = re.search(r"\bFrom ([A-Z][\w&'\-]+(?: [A-Z&][\w&'\-]+){0,3})", about or "")
    if m:
        return m.group(1).strip(), "about_from_phrase"
    w = _norm_words(title)
    if not w:
        return "", "none"
    best = ""
    for n in (3, 2, 1):
        cand = " ".join(w[:n])
        if cand in lex and w[0].lower() not in GENERIC_FIRST_WORDS and not w[0][0].isdigit():
            if n > 1 and lex[cand] < 3:
                continue
            best = cand
            break
    if best:
        # prefer the shortest prefix that has the same support (avoid absorbing product words)
        for n in (1, 2):
            short = " ".join(w[:n])
            if short in lex and lex[short] == lex.get(best, 0) and len(short) < len(best):
                best = short
                break
        return best, "title_prefix_frequency"
    if w[0][0].isupper() and w[0].lower() not in GENERIC_FIRST_WORDS and not w[0][0].isdigit():
        return w[0], "title_first_word"
    return "", "none"


def main() -> None:
    s = get_settings()
    df = pd.read_csv(s.raw_csv)
    print(f"raw rows: {len(df)}")
    lex = build_brand_lexicon(df["Product Name"].fillna(""))

    rows = []
    for rd in df.to_dict("records"):
        rd = {k: (v if isinstance(v, str) else None) for k, v in rd.items()}
        title = _clean_text(rd.get("Product Name"))
        if not title:
            continue
        about = _clean_text(rd.get("About Product"))
        tech = _clean_text(rd.get("Technical Details"))
        spec = parse_specs(rd.get("Product Specification"))
        cat = rd.get("Category") if isinstance(rd.get("Category"), str) else ""
        cats = [c.strip() for c in cat.split("|")] if cat else []
        pmin, pmax = parse_price(rd.get("Selling Price"))
        features = [f.strip() for f in about.split("|") if f.strip()]
        blob = " ".join([title, about, tech])
        materials = extract_materials(title, features)
        eco = find_terms(blob, ECO_CLAIMS)
        safety = [k for k, p in SAFETY_PATTERNS.items() if re.search(p, blob, re.I)]
        age_years, age_text = parse_age(spec)
        brand, brand_src = infer_brand(title, about, lex)
        pack = parse_pack(title) or parse_pack(about)
        oz = parse_ounces(title)
        uid = rd["Uniq Id"]
        rows.append({
            "id": uid,
            "doc_id": f"amz2020-{uid[:10]}",
            "sku": spec.get("asin", ""),
            "model_number": rd.get("Model Number") or "",
            "title": title,
            "brand": brand,
            "brand_source": brand_src,
            "category": " > ".join(cats),
            "top_category": cats[0] if cats else "Uncategorized",
            "sub_category": cats[1] if len(cats) > 1 else "",
            "price": pmin,
            "price_max": pmax,
            "price_is_range": bool(pmin is not None and pmax is not None and pmax > pmin),
            "rating": np.nan,  # not present in the 2020 dataset; never fabricated
            "features": features[:12],
            "description": tech[:1500],
            "ingredients": materials,  # dataset has no ingredients; materials are the analogous field
            "eco_claims": eco,
            "safety_flags": safety,
            "age_min_years": age_years,
            "age_text": age_text,
            "unit_count": pack,
            "price_per_unit": round(pmin / pack, 3) if (pmin and pack) else None,
            "ounces": oz,
            "price_per_oz": round(pmin / oz, 3) if (pmin and oz) else None,
            "shipping_weight": rd.get("Shipping Weight") or "",
            "url": rd.get("Product Url") or "",
            "image": (rd.get("Image") or "").split("|")[0],
            "is_amazon_seller": rd.get("Is Amazon Seller") == "Y",
        })
    out = pd.DataFrame(rows).drop_duplicates("id")
    s.products_parquet.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(s.products_parquet, index=False)
    print(f"products: {len(out)} -> {s.products_parquet}")
    print(f"  with price: {out['price'].notna().mean():.1%}  with sku: {(out['sku'] != '').mean():.1%}  "
          f"with brand: {(out['brand'] != '').mean():.1%}  with materials: {out['ingredients'].str.len().gt(0).mean():.1%}  "
          f"with age: {out['age_min_years'].notna().mean():.1%}")
    print(out["top_category"].value_counts().head(8).to_string())


if __name__ == "__main__":
    main()
