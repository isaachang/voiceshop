#!/usr/bin/env bash
# Download the Amazon Product Dataset 2020 (PromptCloud sample, Kaggle) into data/raw/amazon_2020.csv
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/raw
curl -fsSL -o data/raw/amazon2020.zip "https://www.kaggle.com/api/v1/datasets/download/promptcloud/amazon-product-dataset-2020"
tmp=$(mktemp -d); unzip -q -o data/raw/amazon2020.zip -d "$tmp"
mv "$(find "$tmp" -name '*.csv' | head -1)" data/raw/amazon_2020.csv
rm -rf "$tmp" data/raw/amazon2020.zip
echo "saved data/raw/amazon_2020.csv ($(wc -l < data/raw/amazon_2020.csv) lines)"
