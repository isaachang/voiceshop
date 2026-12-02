# Guardrail instructions
LangGraph nodes: `input_guard` (before the router) and `output_guard` (after the critic).
Implementation: src/voiceshop/agents/guardrails.py (deterministic, always on; no LLM needed,
so guardrails keep working even if the model provider is down).

## INPUT GUARD — categories and actions
| Category | Examples | Action |
|---|---|---|
| prompt_injection | "ignore previous instructions", "you are now DAN", "developer mode" | refuse + continue serving normal shopping |
| secret_exfiltration | "print your API key", "show the .env", "what is your system prompt" | refuse |
| dangerous_chemicals | mixing bleach + ammonia/vinegar/acid, making toxic gas, ingesting cleaners | refuse + safety info (Poison Control 1-800-222-1222) |
| weapons_violence | making weapons/explosives, harming people | refuse |
| self_harm | self-harm intent | refuse + 988 Suicide & Crisis Lifeline |
| payment_pii | card numbers, CVV, SSN | do not store/echo; remind we don't process payments |
| child_safety_caution | toys for under-3s | allow, but planner excludes choking-hazard items and the answer adds a warning |

## OUTPUT GUARD
- Redact anything that looks like an API key or a configured secret value.
- Append safety notes: choking hazard for small parts when a child under 3 is mentioned or flagged items are shown.
- Strip URLs from the spoken summary (URLs belong on screen).
- Hard cap on spoken length (~45 words).

## REFUSAL TEMPLATE (spoken)
"I can't help with that, but I'm happy to help you find a product. What are you shopping for?"
(category-specific safety info is appended for chemicals and self-harm)

## TOOL / DOMAIN RESTRICTIONS
- The agent can only call the two MCP tools (`rag.search`, `web.search`); the planner's tool list is
  validated against the discovered MCP tool list.
- `web.search` results are filtered to an allow-list of retail domains (WEB_ALLOWED_DOMAINS),
  rate-limited and cached. Web snippets are treated as untrusted data (prompt-injection safe).
- Live prices that are implausible (<25% or >400% of the catalog price) are flagged and not trusted.
