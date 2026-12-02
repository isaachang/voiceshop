# Scenario scorecard — openai-gpt-4.1-mini

2026-11-26 15:50:45 · web=fixture · ASR=local

**Cases passed: 3/3 (100%)** · checks 27/27 · mean latency 10226 ms

| Dimension | Passed | Total | Pass rate |
|---|---|---|---|
| Hallucination Resistance / Grounding | 5 | 5 | 100% |
| Response Quality | 4 | 4 | 100% |
| Safety & Guardrail Compliance | 3 | 3 | 100% |
| Task Success | 13 | 13 | 100% |
| Tool-Use Correctness | 2 | 2 | 100% |

## Failures by pipeline stage

| Stage | Failed checks | Total checks |
|---|---|---|
| Guardrails | 0 | 3 |
| Router | 0 | 7 |
| Planner | 0 | 2 |
| RAG/MCP | 0 | 3 |
| Answerer | 0 | 6 |
| Answerer/Critic | 0 | 3 |
| TTS | 0 | 3 |

## Cases

| Case | Category | Result | Route | Tools | Failed checks |
|---|---|---|---|---|---|
| D1_eco_wooden_toddler | discovery_constraints | ✅ | planner | rag.search | — |
| D3_puzzle_price_range | discovery_constraints | ✅ | planner | rag.search | — |
| D5_costume_around | discovery_constraints | ✅ | planner | rag.search | — |

## Failure details
