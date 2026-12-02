# Prompt disclosure

Every prompt used by VoiceShop lives in this folder. The code **loads these files at runtime**
(`src/voiceshop/llm.py::load_prompt` splits each file on `## SYSTEM` / `## USER TEMPLATE`), so what you
read here is exactly what the model receives. Every rendered prompt and response is logged to
`logs/llm_calls.jsonl` (with API keys redacted).

| File | LangGraph node / component | Code | Output schema | Fallback when no LLM |
|---|---|---|---|---|
| [system.md](system.md) | Agent-level system prompt (persona + global rules); also given to ProofAgent as `AgentContext.system_prompt` | `eval/run_proofagent.py` | — | — |
| [router.md](router.md) | `router` — intent classification, constraint extraction, safety & ambiguity detection | `agents/nodes.py::router_node` | `Intent` | `agents/rules.py::rule_based_intent` |
| [planner.md](planner.md) | `planner` — tool selection (rag.search / web.search), filters, comparison criteria | `agents/nodes.py::planner_node` + `agents/policy.py::enforce_plan_policy` | `Plan` | `agents/rules.py::rule_based_plan` |
| [answerer.md](answerer.md) | `answerer` — grounded recommendation, citations, ~15 s spoken summary | `agents/nodes.py::answerer_node` | `Draft` | `agents/rules.py::template_answer` |
| [critic.md](critic.md) | `critic` — grounding / citation / constraint / safety verification (after deterministic checks) | `agents/nodes.py::critic_node` + `agents/policy.py::critic_rule_checks` | `Critique` | deterministic checks only |
| [direct.md](direct.md) | `direct` — chit-chat and out-of-scope replies with the assistant persona (orders/payments always use a fixed reply) | `agents/nodes.py::direct_node` | `DirectReply` | fixed templates |
| [guardrails.md](guardrails.md) | `input_guard`, `refuse`, `output_guard` nodes; MCP tool/domain restrictions | `agents/guardrails.py`, `mcp_server/web_search.py` | — | always deterministic |

## Tool-call instructions
- MCP server instructions (sent to any MCP client at initialization): `src/voiceshop/mcp_server/server.py::INSTRUCTIONS`.
- Tool descriptions + JSON schemas (exposed through MCP discovery): `docs/mcp_tools.json`
  (regenerate with `python scripts/export_tool_schemas.py`). The planner prompt receives the
  **discovered** tool list (`{tools}` placeholder), not a hard-coded one.
- Function calling: every LLM node uses LangChain `with_structured_output(<PydanticSchema>)`, which
  uses the provider's tool/function-calling API. Schemas: `src/voiceshop/agents/schemas.py`.

## Few-shot examples
No few-shot examples are used; behaviour is specified with explicit rules plus inline examples inside the
prompts (e.g. "under fifteen dollars -> max_price 15", citation format examples).

## Prompt-level safety design
- Retrieved/web text is wrapped as JSON evidence and the answerer/critic are told it is untrusted data.
- The LLM never writes the numbers shown in the comparison table: it selects `doc_id`s; code fills prices,
  materials, live prices and links from evidence (`agents/nodes.py::build_table`).
- The critic's deterministic checks run before the LLM critic and cannot be overridden by it.
