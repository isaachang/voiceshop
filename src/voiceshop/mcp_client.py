"""Synchronous MCP client used by the LangGraph Retriever node.

Keeps ONE persistent MCP session (stdio subprocess or streamable-HTTP) on a background event loop,
so the index is loaded once and every node can call tools synchronously.
Supports tool discovery (list_tools) and logs every call from the client side.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import threading
from contextlib import AsyncExitStack
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from .config import get_settings
from .logging_utils import Timer, log_event


class MCPToolClient:
    def __init__(self, transport: str | None = None, url: str | None = None) -> None:
        s = get_settings()
        self.transport = (transport or s.mcp_transport).lower()
        self.url = url or s.mcp_http_url
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp-client")
        self._thread.start()
        self._stack: AsyncExitStack | None = None
        self.session: ClientSession | None = None
        self.tools: list[dict] = []
        self._run(self._connect(), timeout=180)

    def _run(self, coro, timeout: float = 60):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=timeout)

    async def _connect(self) -> None:
        self._stack = AsyncExitStack()
        if self.transport in ("http", "streamable-http"):
            from mcp.client.streamable_http import streamablehttp_client
            read, write, _ = await self._stack.enter_async_context(streamablehttp_client(self.url))
        else:
            params = StdioServerParameters(
                command=sys.executable,
                args=["-m", "voiceshop.mcp_server.server", "--warm"],
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
                cwd=str(get_settings().root),
            )
            read, write = await self._stack.enter_async_context(stdio_client(params))
        self.session = await self._stack.enter_async_context(ClientSession(read, write))
        await self.session.initialize()
        listed = await self.session.list_tools()
        self.tools = [{"name": t.name, "description": t.description, "input_schema": t.inputSchema}
                      for t in listed.tools]
        log_event("mcp_client", {"event": "connected", "transport": self.transport,
                                 "tools": [t["name"] for t in self.tools]})

    def call(self, name: str, args: dict[str, Any], timeout: float = 60) -> dict:
        async def _call():
            return await self.session.call_tool(name, args)
        with Timer() as t:
            res = self._run(_call(), timeout=timeout)
        payload: dict
        if getattr(res, "structuredContent", None):
            payload = res.structuredContent
            if set(payload) == {"result"}:
                payload = payload["result"]
        else:
            text = "".join(getattr(c, "text", "") for c in res.content)
            try:
                payload = json.loads(text)
            except Exception:
                payload = {"raw": text}
        if res.isError:
            payload = {"error": payload if isinstance(payload, str) else json.dumps(payload)[:500], "results": []}
        log_event("mcp_client", {"event": "call", "tool": name, "args": args, "latency_ms": t.ms,
                                 "n_results": len(payload.get("results", [])) if isinstance(payload, dict) else None,
                                 "error": payload.get("error") if isinstance(payload, dict) else None})
        payload["_latency_ms"] = t.ms
        return payload

    def close(self) -> None:
        if self._stack:
            try:
                self._run(self._stack.aclose(), timeout=10)
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)


_client: MCPToolClient | None = None
_client_lock = threading.Lock()


def get_mcp_client() -> MCPToolClient:
    global _client
    with _client_lock:
        if _client is None:
            _client = MCPToolClient()
        return _client
