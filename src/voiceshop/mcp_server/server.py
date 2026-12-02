"""VoiceShop MCP server: exactly two tools, `rag.search` (private catalog) and `web.search` (live web).

Run:
  stdio (default, spawned by the agent / Claude Desktop / MCP Inspector):
      python -m voiceshop.mcp_server.server
  streamable HTTP:
      python -m voiceshop.mcp_server.server --transport streamable-http --port 8765

Every call is logged (request, response summary, latency, sources) to logs/mcp_tool_calls.jsonl.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from ..logging_utils import log_event
from .web_search import RateLimitExceeded, WebSearch

INSTRUCTIONS = (
    "VoiceShop product-discovery tools. Use `rag.search` for product facts from the private Amazon 2020 "
    "catalog (cite doc_id). Use `web.search` only for CURRENT price, availability, or live ratings; "
    "cite the returned url. Private catalog prices are January-2020 snapshots."
)

mcp = FastMCP("voiceshop-tools", instructions=INSTRUCTIONS)
_web: WebSearch | None = None


def _web_search() -> WebSearch:
    global _web
    if _web is None:
        _web = WebSearch()
    return _web


def _log(tool: str, req: dict, resp: dict, t0: float, call_id: str, error: str | None = None) -> None:
    results = resp.get("results", []) if isinstance(resp, dict) else []
    log_event("mcp_tool_calls", {
        "call_id": call_id, "tool": tool, "request": req,
        "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        "n_results": len(results), "error": error,
        "sources": [r.get("doc_id") or r.get("url") for r in results],
        "cached": resp.get("cached") if isinstance(resp, dict) else None,
        "response": resp,
    })


@mcp.tool(
    name="rag.search",
    title="Private catalog search",
    description=(
        "Hybrid search (dense vectors + BM25 + cross-encoder rerank) over the private Amazon Product "
        "Dataset 2020 catalog with metadata filters. Returns products with doc_id for citation. "
        "rating is always null (not present in the dataset)."
    ),
)
def rag_search(
    query: Annotated[str, Field(description="Natural-language product need, e.g. 'wooden toddler toy'")],
    max_price: Annotated[float | None, Field(description="Max price in USD", ge=0)] = None,
    min_price: Annotated[float | None, Field(description="Min price in USD", ge=0)] = None,
    categories: Annotated[list[str] | None, Field(description="Category path substrings, any-match")] = None,
    brand: Annotated[str | None, Field(description="Brand name (fuzzy)")] = None,
    materials: Annotated[list[str] | None, Field(description="Materials the product must mention, any-match")] = None,
    eco_required: Annotated[bool, Field(description="Only products with an eco/non-toxic claim")] = False,
    child_age_years: Annotated[float | None, Field(description="Child's age; excludes products rated for older kids")] = None,
    exclude_safety_flags: Annotated[list[str] | None, Field(
        description="Exclude products with these flags: choking_hazard, not_under_3, battery, magnets")] = None,
    k: Annotated[int, Field(description="Number of results", ge=1, le=10)] = 5,
    match_query: Annotated[str | None, Field(
        description="Core product type for the relevance gate, without adjectives/materials (e.g. 'toy', 'cleaner')")] = None,
) -> dict:
    from ..retrieval.hybrid import get_index
    call_id, t0 = uuid.uuid4().hex[:8], time.perf_counter()
    filters = {"max_price": max_price, "min_price": min_price, "categories": categories or [], "brand": brand,
               "materials": materials or [], "eco_required": eco_required, "child_age_years": child_age_years,
               "exclude_safety_flags": exclude_safety_flags or []}
    req = {"query": query, "k": k, "match_query": match_query, **filters}
    try:
        resp = get_index().search(query, filters, k=k, match_query=match_query)
        resp["call_id"] = call_id
        _log("rag.search", req, resp, t0, call_id)
        return resp
    except Exception as e:  # never crash the server; surface the error to the agent
        resp = {"query": query, "results": [], "error": f"{type(e).__name__}: {e}", "call_id": call_id}
        _log("rag.search", req, resp, t0, call_id, error=str(e))
        return resp


@mcp.tool(
    name="web.search",
    title="Live web search",
    description=(
        "Live web search via a licensed search API (Serper/Brave/Tavily). Use for current price, "
        "availability or ratings. Results restricted to allow-listed retail domains, cached (TTL), "
        "and rate-limited. Returns {title, url, snippet, price?, availability?, rating?}."
    ),
)
async def web_search(
    query: Annotated[str, Field(description="Search query, e.g. product title + 'price'", max_length=200)],
    max_results: Annotated[int, Field(ge=1, le=10)] = 5,
    mode: Annotated[Literal["web", "shopping"], Field(description="'shopping' returns structured prices")] = "web",
) -> dict:
    call_id, t0 = uuid.uuid4().hex[:8], time.perf_counter()
    req = {"query": query, "max_results": max_results, "mode": mode}
    try:
        # Run the blocking HTTP call in a worker thread so several web.search calls from one turn overlap
        # (a sync tool would block the server's event loop and serialize them).
        resp = await asyncio.to_thread(_web_search().search, query, max_results=max_results, mode=mode)
        resp["call_id"] = call_id
        _log("web.search", req, resp, t0, call_id, error=resp.get("error"))
        return resp
    except RateLimitExceeded as e:
        resp = {"query": query, "results": [], "error": str(e), "rate_limited": True, "call_id": call_id}
    except Exception as e:
        resp = {"query": query, "results": [], "error": f"{type(e).__name__}: {e}", "call_id": call_id}
    _log("web.search", req, resp, t0, call_id, error=resp["error"])
    return resp


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--transport", default="stdio", choices=["stdio", "streamable-http", "sse"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--warm", action="store_true", help="load the index before serving")
    a = ap.parse_args()
    if a.warm or a.transport != "stdio":
        from ..retrieval.hybrid import get_index
        get_index()
        print("[voiceshop-mcp] index loaded", file=sys.stderr)
    if a.transport == "stdio":
        mcp.run("stdio")
    else:
        mcp.settings.host, mcp.settings.port = a.host, a.port
        mcp.run(a.transport)


if __name__ == "__main__":
    main()
