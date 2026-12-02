"""Hybrid retrieval over the private catalog.

Pipeline:  dense (FAISS, bge-small) top-N  +  BM25 top-N
           -> Reciprocal Rank Fusion
           -> metadata filters (price, category, brand, materials, eco, age, safety)
           -> cross-encoder rerank (optional)
           -> top-k with provenance (doc_id, sku) and per-filter diagnostics.
"""
from __future__ import annotations

import json
import pickle
import threading
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import faiss
import numpy as np
import pandas as pd
from rapidfuzz import fuzz

from ..config import get_settings
from ..data.build_index import tokenize


@dataclass
class Filters:
    max_price: float | None = None
    min_price: float | None = None
    categories: list[str] = field(default_factory=list)   # substring match on category path (any)
    brand: str | None = None                                # fuzzy match
    materials: list[str] = field(default_factory=list)     # product must mention at least one
    eco_required: bool = False                              # product must carry an eco claim
    child_age_years: float | None = None                    # product min age must be <= this
    exclude_safety_flags: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Filters":
        d = d or {}
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__ and v not in (None, "", [])}
        return cls(**known)


class HybridIndex:
    def __init__(self) -> None:
        s = get_settings()
        self.settings = s
        self.df = pd.read_parquet(s.products_parquet).reset_index(drop=True)
        self.index = faiss.read_index(str(s.index_dir / "products.faiss"))
        with open(s.index_dir / "bm25.pkl", "rb") as f:
            self.bm25 = pickle.load(f)
        meta = json.loads((s.index_dir / "meta.json").read_text())
        from fastembed import TextEmbedding
        self.embedder = TextEmbedding(model_name=meta["embed_model"])
        self.reranker = None
        if s.use_reranker:
            try:
                from fastembed.rerank.cross_encoder import TextCrossEncoder
                self.reranker = TextCrossEncoder(model_name=s.rerank_model)
            except Exception as e:  # reranker is optional
                print(f"[hybrid] reranker disabled: {e}")
        self._lock = threading.Lock()
        self._lower_cat = self.df["category"].fillna("").str.lower().str.replace("&", "and", regex=False)
        self._blob = (self.df["title"] + " " + self.df["features"].apply(" ".join) + " "
                      + self.df["description"].fillna("")).str.lower()

    # ---------- candidate generation ----------
    def _dense(self, query: str, n: int) -> list[int]:
        with self._lock:
            q = np.array(list(self.embedder.query_embed([query])), dtype="float32")
        faiss.normalize_L2(q)
        _, idx = self.index.search(q, n)
        return [int(i) for i in idx[0] if i >= 0]

    def _sparse(self, query: str, n: int) -> list[int]:
        scores = self.bm25.get_scores(tokenize(query))
        return [int(i) for i in np.argsort(-scores)[:n] if scores[i] > 0]

    @staticmethod
    def _rrf(lists: list[list[int]], k: int = 60) -> dict[int, float]:
        out: dict[int, float] = {}
        for lst in lists:
            for rank, i in enumerate(lst):
                out[i] = out.get(i, 0.0) + 1.0 / (k + rank + 1)
        return out

    # ---------- filters ----------
    def _passes(self, i: int, f: Filters) -> tuple[bool, str | None]:
        r = self.df.iloc[i]
        price = r["price"]
        if f.max_price is not None and (pd.isna(price) or price > f.max_price):
            return False, "price_above_max" if not pd.isna(price) else "price_unknown"
        if f.min_price is not None and (pd.isna(price) or price < f.min_price):
            return False, "price_below_min"
        if f.categories and not any(c.lower().replace("&", "and").strip() in self._lower_cat.iloc[i] for c in f.categories):
            return False, "category"
        if f.brand and fuzz.partial_ratio(f.brand.lower(), (r["brand"] + " " + r["title"]).lower()) < 85:
            return False, "brand"
        if f.materials:
            mats = [m.lower() for m in r["ingredients"]]
            blob = self._blob.iloc[i]
            if not any(m.lower() in mats or m.lower() in blob for m in f.materials):
                return False, "material"
        if f.eco_required and len(r["eco_claims"]) == 0:
            return False, "no_eco_claim"
        if f.child_age_years is not None and not pd.isna(r["age_min_years"]) and r["age_min_years"] > f.child_age_years:
            return False, "age_too_young"
        if f.exclude_safety_flags and set(f.exclude_safety_flags) & set(r["safety_flags"]):
            return False, "safety_flag"
        return True, None

    # ---------- public ----------
    def search(self, query: str, filters: dict | Filters | None = None, k: int = 5,
               candidates: int = 150, rerank: bool = True, match_query: str | None = None) -> dict:
        """match_query: the core product type (no adjectives such as 'eco' or materials). Ranking uses the
        full query; the relevance gate ("does the catalog carry this at all?") uses match_query."""
        f = filters if isinstance(filters, Filters) else Filters.from_dict(filters)
        dense = self._dense(query, candidates)
        sparse = self._sparse(query, candidates)
        fused = self._rrf([dense, sparse])
        ranked = sorted(fused, key=fused.get, reverse=True)

        kept, rejected = [], {}
        for i in ranked:
            ok, why = self._passes(i, f)
            if ok:
                kept.append(i)
            else:
                rejected[why] = rejected.get(why, 0) + 1
        pool = kept[: max(k * 5, 25)]

        scores = {i: fused[i] for i in pool}
        rerank_scores: dict[int, float] = {}
        if rerank and self.reranker is not None and pool:
            docs = [self._rerank_text(i) for i in pool]
            with self._lock:
                rs = list(self.reranker.rerank(query, docs))
            rerank_scores = {i: float(s) for i, s in zip(pool, rs)}
            pool = sorted(pool, key=lambda i: rerank_scores[i], reverse=True)

        results = [self._record(i, scores[i], rerank_scores.get(i)) for i in pool[:k]]
        if self.reranker is not None and results:
            mq = match_query or query
            ids = pool[:k]
            with self._lock:
                by_cat = list(self.reranker.rerank(mq, [self._match_text(i) for i in ids]))
                by_feat = list(self.reranker.rerank(mq, [self._rerank_text(i) for i in ids]))
            for r, i, a, b in zip(results, ids, by_cat, by_feat):
                a, b = float(a), float(b)
                # Two views of the same product. Title+category is the primary signal: it recognises
                # category-level requests ("arts and crafts set" -> a paint set filed under Arts & Crafts).
                # Feature text may lift it only halfway (mean), so a teether whose care text mentions
                # "dish soap" cannot pass on features alone. Products with no category (many costumes) use the
                # feature view. See docs/evaluation.md, Failure 9.
                has_cat = bool(str(self.df.iloc[i].get("category") or "").strip())
                score = max(a, (a + b) / 2) if has_cat else b
                r["score_match"] = round(score, 4)
                r["score_match_views"] = {"title_category": round(a, 3), "title_features": round(b, 3)}
        return {
            "query": query,
            "filters": asdict(f),
            "results": results,
            "diagnostics": {
                "dense_candidates": len(dense), "bm25_candidates": len(sparse),
                "after_filters": len(kept), "rejected_by_filter": rejected,
                "reranked": bool(rerank_scores),
                "top_rerank_score": max(rerank_scores.values()) if rerank_scores else None,
                "match_query": match_query or query,
                "top_match_score": max((r.get("score_match", -99) for r in results), default=None),
            },
        }

    def _rerank_text(self, i: int) -> str:
        r = self.df.iloc[i]
        return f"{r['title']}. {' '.join(list(r['features'])[:4])}"[:600]

    def _match_text(self, i: int) -> str:
        """Title + last two category levels, for the relevance gate."""
        r = self.df.iloc[i]
        parts = [x.strip() for x in str(r.get("category") or "").split("|") if x.strip()]
        cat = " > ".join(parts[-2:])
        return f"{r['title']} ({cat})" if cat else str(r["title"])

    def _record(self, i: int, fused: float, rerank: float | None) -> dict:
        r = self.df.iloc[i]
        def clean(v):
            if isinstance(v, (np.ndarray, list)):
                return [str(x) for x in v]
            if isinstance(v, (float, np.floating)) and np.isnan(v):
                return None
            if isinstance(v, np.generic):
                return v.item()
            return v
        return {
            "doc_id": r["doc_id"], "sku": r["sku"] or None, "title": r["title"],
            "brand": r["brand"] or None, "brand_source": r["brand_source"],
            "price": clean(r["price"]), "price_max": clean(r["price_max"]),
            "price_is_range": bool(r["price_is_range"]), "rating": None,
            "ingredients": clean(r["ingredients"]), "eco_claims": clean(r["eco_claims"]),
            "safety_flags": clean(r["safety_flags"]), "age_text": r["age_text"] or None,
            "category": r["category"], "features": clean(r["features"])[:5],
            "price_per_unit": clean(r["price_per_unit"]), "unit_count": clean(r["unit_count"]),
            "price_per_oz": clean(r["price_per_oz"]), "url": r["url"],
            "score_fused": round(float(fused), 5),
            "score_rerank": round(rerank, 4) if rerank is not None else None,
            "source": "private_catalog:amazon_2020",
        }

    def get(self, doc_id: str) -> dict | None:
        hit = self.df.index[self.df["doc_id"] == doc_id]
        return self._record(int(hit[0]), 0.0, None) if len(hit) else None


@lru_cache(maxsize=1)
def get_index() -> HybridIndex:
    return HybridIndex()
