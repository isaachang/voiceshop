# Architecture

## LangGraph flow
Rendered from the compiled graph (`python -c "from voiceshop.agents.graph import mermaid; print(mermaid())"`):

```mermaid
graph TD;
  START([start]) --> asr
  asr --> input_guard
  input_guard -. blocked .-> refuse
  input_guard -. allowed .-> router
  router -. unsafe .-> refuse
  router -. chitchat / out_of_scope .-> direct
  router -. ambiguous .-> clarify
  router -. product task .-> planner
  planner --> retriever
  retriever -- "MCP: rag.search / web.search" --> answerer
  answerer --> critic
  critic -. revise (max 1) .-> answerer
  critic -. pass / fallback .-> finalize
  refuse --> finalize
  clarify --> finalize
  direct --> finalize
  finalize["finalize (output_guard)"] --> tts
  tts --> END([end])
```

## Nodes

| Node | Agent role | LLM? | What it does | Logged in trace |
|---|---|---|---|---|
| `asr` | Speech recognition | — | OpenAI `gpt-4o-mini-transcribe` (default; `whisper-1` adds segment timestamps) or local faster-whisper | text, segments, language, duration |
| `input_guard` | Guardrail | no | regex/rule guard: injection, secret exfiltration, chemicals, weapons, self-harm, doxxing, piracy, payment PII (sanitized), under-3 caution | category, action |
| `router` | **Router / intent classifier** | yes (`prompts/router.md`) | task, constraints (budget, age, materials, eco, brand), needs_live, ambiguity; rule-extracted numbers back-fill anything the LLM drops | Intent JSON |
| `planner` | **Planner** | yes for comparisons / multi-item requests (`prompts/planner.md`); single-product requests use the rules plan (fast path, saves ~2.8 s) | chooses tools from the **discovered** MCP tool list, filters, comparison criteria; then `enforce_plan_policy` validates it | Plan JSON + policy actions |
| `retriever` | **Retriever (agentic RAG)** | no | executes the plan over MCP: search → relax filters if nothing matches → top up alternatives → relevance gate → live web per product → reconcile | every tool call (args, latency, sources, cache) + notes |
| `answerer` | **Answerer** | yes (`prompts/answerer.md`) | picks ≤3 doc_ids, writes cited answer + ≤40-word spoken summary | Draft JSON |
| `critic` | **Critic** | rules + LLM (`prompts/critic.md`) | deterministic checks (citations exist, every $ matches evidence, budget, rating provenance, unsupported claims, length, secrets) then LLM check; `revise` once, else deterministic fallback | issues, verdict |
| `refuse` / `clarify` / `direct` | Safety / dialogue | no | refusal with safety info / one clarifying question / chit-chat & out-of-scope | category |
| `finalize` | Output guard | no | builds comparison table **from evidence (not from LLM text)**, citations, safety notes, redaction, spoken-length cap | guards applied |
| `tts` | Speech synthesis | — | OpenAI TTS or macOS `say` | provider, est. seconds |

In the web UI (`src/voiceshop/api/server.py`) the graph runs with `synthesize=False`. Speech is generated
afterwards by `GET /api/tts/{turn_id}` and streamed to the browser while OpenAI produces it, so the answer text
and cards appear before the audio and playback starts after the first chunk. The CLI, the evaluation suites
and the Streamlit backup UI still run the `tts` node as before.

## Web UI (`web/`, `src/voiceshop/api/`)
- **Streaming steps.** `VoiceShopSession.stream()` yields each node's update as it finishes; `POST /api/turn`
  turns these into Server-Sent Events.
- **Plain-language labels.** `api/present.py` maps every trace entry to a plain step ("Found 6 matches in our
  catalog", "Checked today's prices for 3 products") and keeps the technical record (node, mode, ms, MCP tool
  calls) for the drawer's **Show technical details** switch.
- **Cards.** **picks** are the answerer's ≤3 products. **more** are the remaining retrieval results: they
  passed the same hard filters but are not reviewed or price-checked, and are labelled so (Show more in chat,
  a slide-to-see row in voice mode).
- See [web/README.md](../web/README.md).

## State (`agents/nodes.py::AgentState`)
`transcript, asr, history (previous turns + shown products), guard_in, intent, plan, policy_actions,
retrieval {candidates, near_misses, web_sources, match_quality, notes, tool_calls}, evidence, draft,
critique, revisions, final {spoken, markdown, table, citations}, tts, trace[]` (trace uses an additive reducer,
so every node appends one step).

## Key design decisions
1. **LLM selects, code fills numbers.** The answerer returns doc_ids + prose; prices, materials, live prices,
   links in the table come from evidence. This eliminates a whole class of hallucinated numbers.
2. **Two-layer planning and criticism.** LLM proposals are validated by deterministic policy
   (mandatory `rag.search`, web only when live info is requested, user constraints always enforced as filters,
   automatic choking-hazard exclusion for under-3s, only discovered tools).
3. **Relevance gate with the core product type.** The cross-encoder scores candidates against the product type
   with soft attributes removed (`"eco-friendly wooden toy"` → `"toy"`); if the best score is < 0 the agent says
   the catalog does not carry the product instead of stretching an unrelated item into a match.
4. **Graceful degradation.** Every LLM node has a rule-based fallback; ASR/TTS fall back to local engines;
   web search errors become a note ("catalog data only"). The demo cannot crash on a provider outage.
5. **Model-agnostic.** `init_chat_model(LLM_MODEL, model_provider=LLM_PROVIDER)` — OpenAI, Anthropic, Gemini,
   Ollama (Llama/Qwen/Mistral), Bedrock. Structured outputs via the provider's function calling.
6. **Multi-turn.** `VoiceShopSession` keeps history and the products shown; follow-ups ("the cheapest one",
   "is the first one in stock?") reuse that evidence and only call `web.search` if live data is needed.
