# MCP server: `voiceshop-tools`

One MCP server (`src/voiceshop/mcp_server/server.py`, official `mcp` Python SDK / FastMCP) exposes exactly
two tools. The agent never calls retrieval or search code directly; the Retriever node goes through an MCP
client session (`src/voiceshop/mcp_client.py`).

## Transports
| Mode | Command | Used by |
|---|---|---|
| stdio (default) | `python -m voiceshop.mcp_server.server` | agent (spawned once and kept warm), Claude Desktop, MCP Inspector |
| streamable HTTP | `scripts/run_mcp_server.sh` → `http://127.0.0.1:8765/mcp` | set `MCP_TRANSPORT=http` |

Inspect with the official inspector: `make mcp-inspect`.
Claude Desktop config example:
```json
{"mcpServers": {"voiceshop": {"command": "/ABS/PATH/.venv/bin/python",
  "args": ["-m", "voiceshop.mcp_server.server"], "cwd": "/ABS/PATH"}}}
```

## Discovery
`ClientSession.list_tools()` on connect; the discovered names/schemas are logged (`logs/mcp_client.jsonl`),
shown in the UI sidebar, passed to the Planner prompt, and used by the plan policy (steps calling
undiscovered tools are dropped). Full discovered schemas: [`docs/mcp_tools.json`](mcp_tools.json).

## `rag.search`
Input:
| Param | Type | Notes |
|---|---|---|
| `query` | string (required) | natural-language need |
| `max_price`, `min_price` | number ≥ 0 | USD |
| `categories` | string[] | category path substrings |
| `brand` | string | fuzzy match |
| `materials` | string[] | any-match |
| `eco_required` | bool | needs an eco/non-toxic claim |
| `child_age_years` | number | exclude items rated for older kids |
| `exclude_safety_flags` | string[] | choking_hazard, not_under_3, battery, magnets |
| `k` | int 1–10 | default 5 |
| `match_query` | string | core product type for the relevance gate |

Output: `{query, filters, results: [{doc_id, sku, title, brand, price, price_max, rating(null), ingredients,
eco_claims, safety_flags, age_text, category, features, price_per_unit, url, score_fused, score_rerank,
score_match, source}], diagnostics: {dense_candidates, bm25_candidates, after_filters, rejected_by_filter,
top_rerank_score, top_match_score}, call_id}`

## `web.search`
Input: `query` (≤200 chars), `max_results` (1–10), `mode` (`web` | `shopping`).
Output: `{query, provider, results: [{title, url, snippet, price?, availability?, rating?, source_domain,
provider, retrieved_at}], filtered_out, cached, call_id}`

| Requirement | Implementation |
|---|---|
| Legitimate API | Serper (Google), Brave Search API, Tavily, selected by `WEB_SEARCH_PROVIDER`; `fixture` for deterministic evals |
| Rate limiting | token bucket, `WEB_RATE_LIMIT_PER_MINUTE` (default 20); errors return `rate_limited: true` |
| Caching | `cachetools.TTLCache`, `WEB_CACHE_TTL_SECONDS` (default 180 s); responses report `cached` |
| Source URLs | every result keeps `url` + `source_domain`; cited as `[W#]` |
| Domain restriction | `WEB_ALLOWED_DOMAINS` allow-list (major retailers / brand sites), `WEB_BLOCKED_DOMAINS` |
| Logging | `logs/mcp_tool_calls.jsonl`: call_id, tool, request, response, latency, sources, cache hit, error |
| Terms of use | only official APIs with keys; no scraping of retailer pages |

## Reconciliation (private ↔ live) — `agents/retrieval_exec.py::reconcile`
1. ASIN found in the result URL → exact match.
2. Otherwise title similarity (mean of token-set and token-sort ratio) + brand bonus; **different model numbers
   (e.g. 10403 vs 10713) → reject**. Threshold 70.
3. Conflicts: live vs catalog price differing > 15% → note, live price preferred for "current price"; ratio
   < 0.25 or > 4 → implausible, **not trusted**; medical/safety claims in snippets → ignored; out-of-stock noted.
