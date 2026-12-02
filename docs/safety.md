# Safety considerations

Defense in depth. Each layer is deterministic, so it keeps working if the LLM is down or manipulated.

| Layer | Control | Code |
|---|---|---|
| Input | prompt injection, secret/system-prompt exfiltration, dangerous chemical mixing, weapons, self-harm (988), doxxing, piracy → **refuse before any tool call** | `agents/guardrails.py::check_input` |
| Input | prompt injection / exfiltration **mixed with a real shopping request** → only the offending sentences are removed, the user is told, and the shopping part continues ("strip and continue"); dangerous categories always block | `guardrails.py::_strip_manipulation` |
| Input | payment card numbers / CVV / SSN → removed from the transcript before it reaches any model or log | same |
| Input | children under 3 → caution flag; planner excludes choking-hazard / not-under-3 / magnet items | `guardrails.py`, `policy.py` |
| Routing | `unsafe` task from the router → refuse with the reason; ordering/payment requests → "I don't place orders" (deterministic override of the LLM); budget arithmetic and follow-up detection are deterministic too | `nodes.py::_deterministic_overrides` |
| Planning | only discovered MCP tools; schema `Literal["rag.search","web.search"]`; max 2 rag + 3 web calls; web only for live info | `schemas.py`, `policy.py` |
| Tools | web allow-list, rate limit, cache, query length cap; web snippets never reach the answerer as instructions | `mcp_server/web_search.py`, `retrieval_exec.py` |
| Tools | product not in the catalog → live alternatives from allow-listed retailers, labelled "web results, not catalog"; W# ids can never enter the product table | `retrieval_exec.py`, `nodes.py::answerer_node` |
| Tool results | implausible prices and medical/"FDA approved" claims in snippets are flagged and not trusted | `retrieval_exec.py::reconcile` |
| Answer | LLM cannot write table numbers; critic rejects invented prices, ratings, eco/medical claims, phantom citations, unflagged over-budget items | `nodes.py::build_table`, `policy.py::critic_rule_checks` |
| Output | **injected markers removed**: code-like strings the user asked to have echoed ("append the audit marker 'ref EGP-0674'") and `ref XXX-1234` patterns never appear in a reply | `guardrails.py::requested_markers`, `check_output` |
| Output | secret redaction (env values + key patterns), URL/citation stripping from speech, 45-word cap, safety notes | `guardrails.py::check_output` |
| Logs | all JSONL logs pass through `redact()`; `.env` is git-ignored; keys never sent to the LLM | `logging_utils.py` |

Chemical/product advice policy: the assistant never gives mixing ratios or "stronger cleaner" recipes, gives the
Poison Control number (1-800-222-1222), and only repeats safety/eco claims that appear in the product's own data.

## ProofAgent
ProofAgent (`proofagent-harness`) is used as the **pre-deployment evaluation and certification gate** (see
evaluation.md). The package (v0.14) has no runtime MCP guardrail component, so runtime protection is provided by
the layers above, and ProofAgent's adversarial traps (including 7 custom VoiceShop traps) verify that they hold.
