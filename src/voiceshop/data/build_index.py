"""Build the hybrid index: FAISS (dense, cosine) + BM25 (sparse) over products.parquet.

Embedded text = title + brand + category + features + materials + eco claims + description snippet.
(The 2020 dataset contains no reviews, so review snippets cannot be included; see docs/data.md.)

Usage:  python -m voiceshop.data.build_index
"""
from __future__ import annotations

import json
import pickle
import re
import time

import faiss
import numpy as np
import pandas as pd
from fastembed import TextEmbedding
from rank_bm25 import BM25Okapi

from ..config import get_settings

TOKEN_RE = re.compile(r"[a-z0-9]+")


def tokenize(text: str) -> list[str]:
    return TOKEN_RE.findall(text.lower())


def doc_text(r: pd.Series) -> str:
    parts = [
        r["title"],
        f"Brand: {r['brand']}" if r["brand"] else "",
        f"Category: {r['category']}" if r["category"] else "",
        " ; ".join(list(r["features"])[:8]),
        "Materials: " + ", ".join(r["ingredients"]) if len(r["ingredients"]) else "",
        "Claims: " + ", ".join(r["eco_claims"]) if len(r["eco_claims"]) else "",
        f"Age: {r['age_text']}" if r["age_text"] else "",
        (r["description"] or "")[:400],
    ]
    return "\n".join(p for p in parts if p)


def main() -> None:
    s = get_settings()
    df = pd.read_parquet(s.products_parquet)
    texts = [doc_text(r) for _, r in df.iterrows()]
    s.index_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    model = TextEmbedding(model_name=s.embed_model)
    vecs = np.array(list(model.embed(texts, batch_size=64)), dtype="float32")
    faiss.normalize_L2(vecs)
    index = faiss.IndexFlatIP(vecs.shape[1])
    index.add(vecs)
    faiss.write_index(index, str(s.index_dir / "products.faiss"))
    print(f"dense: {vecs.shape} in {time.time() - t0:.1f}s")

    bm25 = BM25Okapi([tokenize(t) for t in texts])
    with open(s.index_dir / "bm25.pkl", "wb") as f:
        pickle.dump(bm25, f)
    with open(s.index_dir / "meta.json", "w") as f:
        json.dump({"embed_model": s.embed_model, "n_docs": len(df), "dim": int(vecs.shape[1]),
                   "doc_ids": df["doc_id"].tolist(), "built_at": time.strftime("%Y-%m-%d %H:%M:%S")}, f)
    print(f"index written to {s.index_dir}")


if __name__ == "__main__":
    main()
