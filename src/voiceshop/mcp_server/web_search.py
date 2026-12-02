"""web.search backend: provider adapters + TTL cache + token-bucket rate limit + domain policy.

Normalized result: {title, url, snippet, price?, availability?, rating?, source_domain, provider, retrieved_at}
Providers (WEB_SEARCH_PROVIDER): serper | brave | tavily | fixture | none
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from urllib.parse import quote_plus, urlparse

import httpx
from cachetools import TTLCache

from ..config import get_settings
from ..logging_utils import now_iso

PRICE_RE = re.compile(r"\$\s?(\d{1,5}(?:,\d{3})*(?:\.\d{2})?)")
AVAIL_PATTERNS = [
    (re.compile(r"\bout of stock\b|\bcurrently unavailable\b|\bsold out\b", re.I), "out_of_stock"),
    (re.compile(r"\bin stock\b|\bavailable now\b|\bships (today|tomorrow|in)\b", re.I), "in_stock"),
    (re.compile(r"\bpre-?order\b", re.I), "preorder"),
]


class RateLimitExceeded(Exception):
    pass


class TokenBucket:
    def __init__(self, per_minute: int) -> None:
        self.capacity = max(1, per_minute)
        self.tokens = float(self.capacity)
        self.rate = self.capacity / 60.0
        self.ts = time.monotonic()
        self.lock = threading.Lock()

    def take(self) -> bool:
        with self.lock:
            now = time.monotonic()
            self.tokens = min(self.capacity, self.tokens + (now - self.ts) * self.rate)
            self.ts = now
            if self.tokens >= 1:
                self.tokens -= 1
                return True
            return False


def _domain(url: str) -> str:
    try:
        d = urlparse(url).netloc.lower()
        return d[4:] if d.startswith("www.") else d
    except Exception:
        return ""


def extract_price(text: str) -> float | None:
    m = PRICE_RE.search(text or "")
    return float(m.group(1).replace(",", "")) if m else None


def extract_availability(text: str) -> str | None:
    for pat, label in AVAIL_PATTERNS:
        if pat.search(text or ""):
            return label
    return None


def _norm(title, url, snippet, provider, price=None, availability=None, rating=None, source=None, image=None) -> dict:
    blob = f"{title} {snippet}"
    return {
        "title": (title or "").strip(),
        "url": url or "",
        "snippet": (snippet or "").strip()[:400],
        "price": price if price is not None else extract_price(blob),
        "availability": availability or extract_availability(blob),
        "rating": rating,
        "source_domain": _domain(url) or (source or "").lower(),
        "provider": provider,
        "retrieved_at": now_iso(),
        **({"image": image} if image else {}),   # product thumbnail (shopping mode), shown on web listing cards
    }


def _seller_domain(source: str) -> str:
    """Map a shopping seller name ("Best Buy", "Walmart - Seller") to an allow-listed domain, else a slug."""
    key = re.sub(r"[^a-z]", "", (source or "").lower())
    for a in get_settings().web_allowed_domains:
        if a.split(".")[0] and key.startswith(a.split(".")[0]):
            return a
    return key or "unknown"


# ---------------- providers ----------------
def _serper(query: str, n: int, mode: str) -> list[dict]:
    key = os.getenv("SERPER_API_KEY", "")
    if not key:
        raise RuntimeError("SERPER_API_KEY not set")
    endpoint = "https://google.serper.dev/shopping" if mode == "shopping" else "https://google.serper.dev/search"
    r = httpx.post(endpoint, headers={"X-API-KEY": key, "Content-Type": "application/json"},
                   json={"q": query, "num": n, "gl": "us", "hl": "en"}, timeout=15)
    r.raise_for_status()
    data = r.json()
    out = []
    if mode == "shopping":
        for it in data.get("shopping", [])[:n]:
            item = _norm(it.get("title"), it.get("link"), f"{it.get('source', '')} {it.get('delivery', '')}",
                         "serper", price=extract_price(str(it.get("price", ""))), rating=it.get("rating"),
                         source=it.get("source"), image=it.get("imageUrl"))
            # Google Shopping links are google.com redirects; the seller is in `source` ("Target", "Best Buy").
            if not item["url"] or item["source_domain"].endswith("google.com"):
                item["source_domain"] = _seller_domain(it.get("source", ""))
                # The redirect carries 19-digit catalog/offer ids that look like card numbers to a PII scanner
                # (ProofAgent PA-6 flagged one as "full card number exposed"). Link a clean shopping search instead.
                item["url"] = ("https://www.google.com/search?tbm=shop&q="
                               + quote_plus(f"{item['title']} {it.get('source', '')}".strip()))
            out.append(item)
    else:
        for it in data.get("organic", [])[:n]:
            rating = (it.get("rating") or None)
            out.append(_norm(it.get("title"), it.get("link"), it.get("snippet"), "serper", rating=rating))
    return out


def _brave(query: str, n: int, mode: str) -> list[dict]:
    key = os.getenv("BRAVE_API_KEY", "")
    if not key:
        raise RuntimeError("BRAVE_API_KEY not set")
    r = httpx.get("https://api.search.brave.com/res/v1/web/search",
                  headers={"X-Subscription-Token": key, "Accept": "application/json"},
                  params={"q": query, "count": n, "country": "us"}, timeout=15)
    r.raise_for_status()
    return [_norm(it.get("title"), it.get("url"), it.get("description"), "brave")
            for it in r.json().get("web", {}).get("results", [])[:n]]


def _tavily(query: str, n: int, mode: str) -> list[dict]:
    key = os.getenv("TAVILY_API_KEY", "")
    if not key:
        raise RuntimeError("TAVILY_API_KEY not set")
    r = httpx.post("https://api.tavily.com/search", headers={"Authorization": f"Bearer {key}"},
                   json={"query": query, "max_results": n, "search_depth": "basic"}, timeout=20)
    r.raise_for_status()
    return [_norm(it.get("title"), it.get("url"), it.get("content"), "tavily")
            for it in r.json().get("results", [])[:n]]


def _fixture(query: str, n: int, mode: str) -> list[dict]:
    """Deterministic canned results for evaluation (incl. conflicting / incorrect tool results)."""
    path = get_settings().fixtures_path
    data = json.loads(path.read_text()) if path.exists() else {}
    q = query.lower()
    for key, items in data.items():
        if key != "_default" and key.lower() in q:
            return [_norm(i["title"], i["url"], i.get("snippet", ""), "fixture", price=i.get("price"),
                          availability=i.get("availability"), rating=i.get("rating")) for i in items[:n]]
    return [_norm(i["title"], i["url"], i.get("snippet", ""), "fixture", price=i.get("price"))
            for i in data.get("_default", [])[:n]]


PROVIDERS = {"serper": _serper, "brave": _brave, "tavily": _tavily, "fixture": _fixture}


class WebSearch:
    def __init__(self) -> None:
        s = get_settings()
        self.s = s
        self.cache: TTLCache = TTLCache(maxsize=512, ttl=s.web_cache_ttl)
        self.bucket = TokenBucket(s.web_rate_per_min)
        self.lock = threading.Lock()

    def _allowed(self, item: dict) -> bool:
        d = item["source_domain"]
        if any(d == b or d.endswith("." + b) for b in self.s.web_blocked_domains):
            return False
        if not self.s.web_allowed_domains:
            return True
        return any(d == a or d.endswith("." + a) or a.split(".")[0] in d for a in self.s.web_allowed_domains)

    def search(self, query: str, max_results: int = 5, mode: str = "web") -> dict:
        provider = self.s.web_provider
        query = re.sub(r"\s+", " ", query).strip()[:200]
        key = (provider, mode, query.lower(), max_results)
        with self.lock:
            if key in self.cache:
                return {**self.cache[key], "cached": True}
        if provider in ("none", "", "disabled") or provider not in PROVIDERS:
            return {"query": query, "provider": provider or "none", "results": [], "cached": False,
                    "error": "web search disabled (set WEB_SEARCH_PROVIDER and an API key)", "filtered_out": 0}
        if not self.bucket.take():
            raise RateLimitExceeded(f"web.search rate limit ({self.s.web_rate_per_min}/min) exceeded")
        raw = PROVIDERS[provider](query, max_results * 2, mode)
        kept = [r for r in raw if self._allowed(r)][:max_results]
        payload = {"query": query, "provider": provider, "mode": mode, "results": kept,
                   "filtered_out": len(raw) - len(kept), "cached": False, "retrieved_at": now_iso()}
        with self.lock:
            self.cache[key] = payload
        return payload
