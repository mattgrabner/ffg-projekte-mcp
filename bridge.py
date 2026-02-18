#!/usr/bin/env python3
"""
Bridge: proxies a local MCP stdio client to the remote HTTP MCP server on Vercel.

Usage (via uv run – no local install needed):
    uv run --with mcp>=1.0.0 bridge.py https://your-app.vercel.app

The self-hosted installer (uv run https://your-app.vercel.app/install.py) sets
this up automatically in Claude Desktop and Cursor.
"""

import argparse
import asyncio
import os
import sys
from typing import Any
from urllib.parse import urlparse

import httpx
from mcp.server import Server
from mcp.server.models import InitializationOptions
import mcp.server.stdio
import mcp.types as types


def _server_name(url: str) -> str:
    hostname = urlparse(url).hostname or "unknown"
    if hostname.endswith(".vercel.app"):
        return hostname[: -len(".vercel.app")]
    return hostname.replace(".", "_").replace("-", "_")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Bridge: stdio MCP client ↔ remote HTTP MCP server")
    parser.add_argument("endpoint", help="Remote MCP server base URL")
    parser.add_argument("--debug", action="store_true", help="Log extra info to stderr")
    return parser.parse_args()


class RemoteBridge:
    def __init__(self, endpoint: str) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.api_key = os.environ.get("MCP_API_KEY")
        self._client = httpx.AsyncClient(timeout=30.0)

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            h["X-API-Key"] = self.api_key
        return h

    async def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "id": 1}
        if params:
            payload["params"] = params
        try:
            resp = await self._client.post(
                f"{self.endpoint}/mcp",
                json=payload,
                headers=self._headers(),
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            return {"jsonrpc": "2.0", "error": {"code": -32603, "message": f"Bridge error: {exc}"}, "id": 1}


async def main() -> None:
    args = _parse_args()
    bridge = RemoteBridge(args.endpoint)
    name = _server_name(args.endpoint)
    server: Server = Server(name)

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        print(f"[bridge] listing tools from {bridge.endpoint}/mcp", file=sys.stderr)
        resp = await bridge.request("tools/list")
        if "result" in resp and "tools" in resp["result"]:
            out = [
                types.Tool(
                    name=t["name"],
                    description=t["description"],
                    inputSchema=t["inputSchema"],
                )
                for t in resp["result"]["tools"]
            ]
            print(f"[bridge] loaded {len(out)} tools", file=sys.stderr)
            return out
        print(f"[bridge] unexpected response: {resp}", file=sys.stderr)
        return []

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]) -> list[types.TextContent]:
        resp = await bridge.request("tools/call", {"name": name, "arguments": arguments})
        if "result" in resp:
            return [
                types.TextContent(type="text", text=c["text"])
                for c in resp["result"].get("content", [])
                if c.get("type") == "text"
            ]
        msg = resp.get("error", {}).get("message", "Unknown error")
        return [types.TextContent(type="text", text=f"Error: {msg}")]

    print(f"[bridge] starting – endpoint: {bridge.endpoint}, server: {name}", file=sys.stderr)
    async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            InitializationOptions(
                server_name=name,
                server_version="0.1.0",
                capabilities=types.ServerCapabilities(tools=types.ToolsCapability(listChanged=True)),
            ),
        )


if __name__ == "__main__":
    asyncio.run(main())
