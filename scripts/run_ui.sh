#!/usr/bin/env bash
# Launch the VoiceShop Streamlit UI (uses .env; falls back to offline-safe providers if keys are missing)
cd "$(dirname "$0")/.."
source .venv/bin/activate
exec streamlit run app/streamlit_app.py --server.port "${PORT:-8501}" --server.headless true --browser.gatherUsageStats false
