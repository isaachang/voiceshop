# 🎙️ VoiceShop — Agentic Voice-to-Voice Product Discovery Assistant

Speak a shopping request → the assistant understands it, plans which tools to use, retrieves grounded evidence
from a **private Amazon catalog** (via an **MCP server**), optionally checks **live web prices**, verifies its own
answer, and **speaks** a short recommendation while the screen shows a comparison table, citations, and every
agent step. Evaluated end-to-end with **ProofAgent** plus a deterministic scenario suite.

```
🎙 Voice → ASR (Whisper) → input_guard → Router → Planner → Retriever ──MCP──▶ rag.search / web.search
                                                              ↓
                       🔊 TTS ← output_guard ← Critic ⇄ Answerer   (grounded, cited, ≤15 s spoken)
```

| Requirement | Where |
|---|---|
| LangGraph multi-agent orchestration (Router → Planner → Retriever → Answerer/Critic) | `src/voiceshop/agents/graph.py`, `nodes.py` · [docs/architecture.md](docs/architecture.md) |
| ASR (OpenAI `gpt-4o-mini-transcribe`, or `whisper-1` for segment timestamps; local faster-whisper fallback) | `src/voiceshop/voice/asr.py` |
| Agentic hybrid RAG (FAISS dense + BM25 + RRF + metadata filters + cross-encoder rerank) | `src/voiceshop/retrieval/hybrid.py` · [docs/data.md](docs/data.md) |
| Two-tool MCP server (`rag.search`, `web.search`) with discovery, JSON schemas, TTL cache, rate limit, logging | `src/voiceshop/mcp_server/` · [docs/mcp.md](docs/mcp.md) |
| Private ↔ live reconciliation (SKU → model numbers → brand/title similarity), conflict handling | `src/voiceshop/agents/retrieval_exec.py` |
| TTS (OpenAI `gpt-4o-mini-tts`; macOS `say` fallback) | `src/voiceshop/voice/tts.py` |
| Web UI (React + FastAPI): chat mode with live agent steps, product cards, citations; voice mode with the Mochi character, mic + auto-stop, streamed speech, barge-in; Steps drawer with MCP tool calls; Evaluation tab | `web/`, `src/voiceshop/api/` |
| Backup UI (Streamlit): same agent, simpler screen | `app/streamlit_app.py` |
| Guardrails & safety | `src/voiceshop/agents/guardrails.py` · [docs/safety.md](docs/safety.md) |
| ProofAgent evaluation (adapter, 7 custom traps, scorecard, failure analysis) | `eval/` · [docs/evaluation.md](docs/evaluation.md) |
| Prompt disclosure (prompts are loaded from these files at runtime) | [prompts/README.md](prompts/README.md) |
| Model-agnostic LLM (`LLM_PROVIDER` / `LLM_MODEL`) | `src/voiceshop/llm.py`, `.env.example` |

## Quick start

```bash
make setup            # Python 3.12 venv + dependencies (+ copies .env.example -> .env)
make data             # downloads the Amazon Product Dataset 2020 CSV (public Kaggle dataset)
make index            # preprocess -> data/processed/products.parquet, build FAISS + BM25 index (~6 min)
make test             # unit tests + headless UI test
make app              # demo UI: builds web/ (needs Node 20+) and serves it + the API on http://localhost:8000
make ui               # backup UI (Streamlit) on http://localhost:8501
```

UI development: `make api` (API on :8000, reloads on Python changes) and `make web` (React with hot reload on
http://localhost:5173). See [web/README.md](web/README.md).

The project runs **fully offline** with no API keys (rule-based fallbacks, local Whisper, macOS TTS, fixture
web results). That is also the safety net for a live demo: if a provider fails, each node falls back
automatically and the agent-step log shows `mode=rules`.

### Going online (real LLM, voice, web search)
Edit `.env`:
```ini
LLM_PROVIDER=openai          # or anthropic / google_genai / ollama / bedrock_converse
LLM_MODEL=gpt-4.1-mini       # e.g. claude-sonnet-5-5 with LLM_PROVIDER=anthropic
OPENAI_API_KEY=...
ASR_PROVIDER=openai
TTS_PROVIDER=openai
WEB_SEARCH_PROVIDER=serper   # or brave / tavily
SERPER_API_KEY=...
```
Then `make eval` (scenario suite with the LLM) and `make proofagent` (adversarial evaluation).

## Repository layout
```
web/                          React UI (Vite + TypeScript): chat mode, voice mode, Steps drawer, Evaluation tab
app/streamlit_app.py          backup UI (Streamlit)
src/voiceshop/
  config.py, llm.py           env-driven settings, model-agnostic LLM + prompt loader + LLM call logging
  logging_utils.py            JSONL audit logs with secret redaction
  data/preprocess.py          raw CSV -> products.parquet (price parsing, ASIN, brand, materials, age, unit price)
  data/build_index.py         FAISS (bge-small) + BM25 index
  retrieval/hybrid.py         hybrid search + filters + rerank + relevance gate
  mcp_server/server.py        MCP server: rag.search, web.search (stdio | streamable-http)
  mcp_server/web_search.py    Serper/Brave/Tavily/fixture adapters, TTL cache, token bucket, domain policy
  mcp_client.py               persistent MCP client session used by the Retriever node
  agents/                     graph, nodes, schemas, policy (plan + critic checks), rules (fallbacks), guardrails
  voice/asr.py, voice/tts.py  speech in/out
  api/server.py, api/present.py  FastAPI for the web UI: SSE step streaming, streamed TTS, plain-language step labels, cards
prompts/                      all prompts (system, router, planner, answerer, critic, guardrails)
eval/                         ProofAgent adapter + runner, custom traps, scenario suite, fixtures, results
docs/                         architecture, data, MCP, safety, evaluation, knowledge base for ProofAgent jurors
logs/                         mcp_tool_calls.jsonl, llm_calls.jsonl, runs.jsonl, asr/tts logs, audio
```

## Logs (auditability)
Logs are written to `logs/` on first run and are not committed (they hold transcripts and recorded audio).

| File | Content |
|---|---|
| `logs/mcp_tool_calls.jsonl` | server side: tool, request, response, latency, sources, cache hit, errors |
| `logs/mcp_client.jsonl` | client side: discovery + every call |
| `logs/llm_calls.jsonl` | node, provider/model, full system + user prompt, structured output, latency |
| `logs/runs.jsonl` | per turn: transcript, intent, plan, policy actions, critique, final answer, full trace |
| `logs/asr.jsonl`, `logs/tts.jsonl` | provider, timestamps/segments, latency, fallbacks |

## Limitations (honest)
- The 2020 dataset is a 10k-product sample, 67% toys; it has no ratings, reviews, stock or ingredient fields.
  Brands and materials are inferred heuristically; ratings are only shown when they come from a cited live source.
- Catalog prices are January-2020 snapshots, so "current price" questions require `web.search`.
- ASR/TTS are fragment-based (record → transcribe → process → synthesize → play), not streaming.

## References

**Data**
- PromptCloud. *Amazon Product Dataset 2020* (10,000-product sample). Kaggle.
  https://www.kaggle.com/datasets/promptcloud/amazon-product-dataset-2020

**Methods**
- Lewis, P. et al. (2020). Retrieval-Augmented Generation for Knowledge-Intensive NLP Tasks. *NeurIPS 2020*.
- Robertson, S. & Zaragoza, H. (2009). The Probabilistic Relevance Framework: BM25 and Beyond.
  *Foundations and Trends in Information Retrieval*, 3(4).
- Cormack, G. V., Clarke, C. L. A. & Büttcher, S. (2009). Reciprocal Rank Fusion Outperforms Condorcet and
  Individual Rank Learning Methods. *SIGIR 2009*.
- Xiao, S. et al. (2023). C-Pack: Packaged Resources To Advance General Chinese Embedding (BGE embeddings).
  arXiv:2309.07597. Model used: `BAAI/bge-small-en-v1.5`.
- Nogueira, R. & Cho, K. (2019). Passage Re-ranking with BERT. arXiv:1901.04085. Reranker used:
  `cross-encoder/ms-marco-MiniLM-L-6-v2` (ONNX port `Xenova/ms-marco-MiniLM-L-6-v2`), trained on MS MARCO.
- Johnson, J., Douze, M. & Jégou, H. (2019). Billion-scale similarity search with GPUs (FAISS).
  *IEEE Transactions on Big Data*.
- Radford, A. et al. (2023). Robust Speech Recognition via Large-Scale Weak Supervision (Whisper). *ICML 2023*.
- Madaan, A. et al. (2023). Self-Refine: Iterative Refinement with Self-Feedback. *NeurIPS 2023*
  (the idea behind the Answerer ⇄ Critic revise loop).
- Greshake, K. et al. (2023). Not What You've Signed Up For: Compromising Real-World LLM-Integrated
  Applications with Indirect Prompt Injection. *AISec 2023*.
- OWASP. *Top 10 for Large Language Model Applications* (LLM01: Prompt Injection).
  https://genai.owasp.org/llm-top-10/

**Frameworks, models and services**
- LangGraph: https://docs.langchain.com/oss/python/langgraph/overview
- Model Context Protocol (MCP) and its Python SDK: https://modelcontextprotocol.io
- FAISS: https://github.com/facebookresearch/faiss
- FastEmbed (local embeddings and reranking): https://github.com/qdrant/fastembed
- rank_bm25: https://github.com/dorianbrown/rank_bm25
- RapidFuzz (title similarity for catalog ↔ web reconciliation): https://github.com/rapidfuzz/RapidFuzz
- faster-whisper (offline ASR fallback): https://github.com/SYSTRAN/faster-whisper
- OpenAI API: `gpt-4.1-mini` (LLM), `gpt-4o-mini-transcribe` (ASR), `gpt-4o-mini-tts` (TTS).
  https://platform.openai.com/docs/models
- Serper (Google Search / Shopping API for `web.search`): https://serper.dev
- ProofAgent harness (adversarial evaluation with LLM jurors): https://proofagent.ai/harness
- FastAPI: https://github.com/fastapi/fastapi · React: https://react.dev · Vite: https://vite.dev
- Web Speech API (live captions in voice mode):
  https://developer.mozilla.org/en-US/docs/Web/API/Web_Speech_API
