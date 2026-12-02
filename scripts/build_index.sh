#!/usr/bin/env bash
# Preprocess the raw CSV and build the FAISS + BM25 hybrid index (~6 min on a laptop CPU)
set -euo pipefail
cd "$(dirname "$0")/.."
source .venv/bin/activate
python -m voiceshop.data.preprocess
python -m voiceshop.data.build_index
