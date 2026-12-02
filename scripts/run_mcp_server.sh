#!/usr/bin/env bash
# Run the VoiceShop MCP server. Default: streamable HTTP on :8765 (use MCP_TRANSPORT=http in .env to connect).
#   scripts/run_mcp_server.sh stdio   -> stdio transport
cd "$(dirname "$0")/.."
source .venv/bin/activate
if [ "${1:-http}" = "stdio" ]; then exec python -m voiceshop.mcp_server.server; fi
exec python -m voiceshop.mcp_server.server --transport streamable-http --port "${PORT:-8765}"
