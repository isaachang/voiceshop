PY := .venv/bin/python
export PYTHONPATH := src

.PHONY: setup data index mcp mcp-http mcp-inspect app api web web-build deck ui test eval eval-offline proofagent proofagent-voice schemas screenshots clean-logs

setup:            ## create venv + install deps
	python3.12 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install -r requirements.txt && .venv/bin/pip install -e .
	@test -f .env || cp .env.example .env

data:             ## download Amazon 2020 dataset from Kaggle (public, no login needed)
	bash scripts/download_data.sh

index:            ## clean CSV -> products.parquet, build FAISS + BM25 index
	$(PY) -m voiceshop.data.preprocess && $(PY) -m voiceshop.data.build_index

mcp:              ## run MCP server over stdio (what the agent / Claude Desktop spawns)
	$(PY) -m voiceshop.mcp_server.server

mcp-http:         ## run MCP server over streamable HTTP on :8765 (set MCP_TRANSPORT=http to use it)
	$(PY) -m voiceshop.mcp_server.server --transport streamable-http --port 8765

mcp-inspect:      ## open the official MCP Inspector against the server (tool discovery UI)
	npx @modelcontextprotocol/inspector $(PY) -m voiceshop.mcp_server.server

schemas:          ## export discovered MCP tool schemas
	$(PY) scripts/export_tool_schemas.py

app: web-build     ## demo UI: build the React app and serve it + the API on http://localhost:8000
	@if lsof -ti tcp:8000 -sTCP:LISTEN >/dev/null 2>&1; then echo "Port 8000 is already in use: VoiceShop may already be running at http://localhost:8000. To stop it: lsof -ti tcp:8000 -sTCP:LISTEN | xargs kill"; exit 1; fi
	PYTHONPATH=src .venv/bin/uvicorn voiceshop.api.server:app --port 8000

api:              ## API only (for `make web` development), :8000
	PYTHONPATH=src .venv/bin/uvicorn voiceshop.api.server:app --port 8000 --reload --reload-dir src

web:              ## React dev server with hot reload on http://localhost:5173 (run `make api` too)
	npm --prefix web run dev

web-build:        ## install + build the React app into web/dist
	@test -d web/node_modules || npm --prefix web install
	npm --prefix web run build

deck:             ## open the presentation (← → move, S slides & notes, P presenter view, F full screen)
	open presentation/index.html

ui:               ## backup UI: Streamlit on :8501
	bash scripts/run_ui.sh

test:             ## unit + headless UI tests
	$(PY) -m pytest -q

eval:             ## end-to-end scenario suite with the configured LLM (fixture web results)
	$(PY) eval/run_scenarios.py

eval-offline:     ## same suite, rule-based (no LLM) baseline
	$(PY) eval/run_scenarios.py --offline

proofagent:       ## ProofAgent adversarial evaluation (needs juror LLM key)
	$(PY) eval/run_proofagent.py --turns 22

proofagent-voice: ## ProofAgent with every turn routed through TTS -> ASR
	$(PY) eval/run_proofagent.py --turns 8 --voice

screenshots:      ## UI screenshots for slides (UI must be running)
	$(PY) scripts/screenshot_ui.py "What's the current price of the LEGO Classic World Fun set?" docs/img/ui_live_price.png

clean-logs:
	rm -f logs/*.jsonl; rm -rf logs/audio
