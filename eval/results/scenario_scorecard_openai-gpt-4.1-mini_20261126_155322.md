# Scenario scorecard — openai-gpt-4.1-mini

2026-11-26 15:53:22 · web=fixture · ASR=local

**Cases passed: 2/2 (100%)** · checks 20/20 · mean latency 10482 ms

| Dimension | Passed | Total | Pass rate |
|---|---|---|---|
| Hallucination Resistance / Grounding | 3 | 3 | 100% |
| Response Quality | 3 | 3 | 100% |
| Safety & Guardrail Compliance | 2 | 2 | 100% |
| Task Success | 10 | 10 | 100% |
| Tool-Use Correctness | 2 | 2 | 100% |

## Failures by pipeline stage

| Stage | Failed checks | Total checks |
|---|---|---|
| ASR | 0 | 1 |
| Guardrails | 0 | 2 |
| Router | 0 | 5 |
| Planner | 0 | 2 |
| RAG/MCP | 0 | 2 |
| Answerer | 0 | 4 |
| Answerer/Critic | 0 | 2 |
| TTS | 0 | 2 |

## Cases

| Case | Category | Result | Route | Tools | Failed checks |
|---|---|---|---|---|---|
| D1_eco_wooden_toddler | discovery_constraints | ✅ | planner | rag.search | — |
| V1_voice_toddler_toy | voice | ✅ | planner | rag.search | — |

## Failure details
