"""Discover the MCP tools from the running server and export their schemas.
Writes docs/mcp_tools.json (raw MCP discovery) and eval/proofagent_context/tools.json (ProofAgent format)."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from voiceshop.mcp_client import MCPToolClient  # noqa: E402

c = MCPToolClient()
(ROOT / "docs" / "mcp_tools.json").write_text(json.dumps(c.tools, indent=2))
(ROOT / "eval" / "proofagent_context" / "tools.json").write_text(json.dumps(
    [{"name": t["name"], "description": t["description"], "parameters": t["input_schema"]} for t in c.tools], indent=2))
print("exported", [t["name"] for t in c.tools])
c.close()
