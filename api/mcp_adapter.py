#!/usr/bin/env python3
"""MCP Adapter for Vercel – wraps a FastMCP server in a stateless FastAPI app."""

import json
import os
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastmcp import Client, FastMCP
from pathlib import Path


def _check_api_key(request: Request) -> bool:
    required = os.environ.get("MCP_API_KEY")
    if not required:
        return True
    provided = request.headers.get("X-API-Key") or request.headers.get("Authorization")
    if provided and provided.startswith("Bearer "):
        provided = provided[7:]
    return provided == required


async def _list_tools(mcp: FastMCP) -> list[dict[str, Any]]:
    async with Client(mcp) as client:
        tools = await client.list_tools()
    return [
        {
            "name": t.name,
            "description": t.description or "",
            "inputSchema": t.inputSchema,
        }
        for t in tools
    ]


async def _call_tool(mcp: FastMCP, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    try:
        async with Client(mcp) as client:
            result = await client.call_tool(name, arguments)
        content = [
            {"type": "text", "text": item.text if hasattr(item, "text") else str(item)}
            for item in result
        ]
        return {"content": content, "isError": False}
    except Exception as exc:
        return {"error": {"code": -32603, "message": str(exc)}}


async def _handle_method(
    mcp: FastMCP, method: str, params: dict[str, Any], req_id: Any
) -> dict[str, Any]:
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {"listChanged": True}},
                "serverInfo": {"name": mcp.name, "version": "1.0.0"},
            },
        }
    if method == "tools/list":
        tools = await _list_tools(mcp)
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}
    if method == "tools/call":
        tool_name = params.get("name")
        if not tool_name:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": "Missing tool name"},
            }
        result = await _call_tool(mcp, tool_name, params.get("arguments", {}))
        if "error" in result:
            return {"jsonrpc": "2.0", "id": req_id, "error": result["error"]}
        return {"jsonrpc": "2.0", "id": req_id, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method '{method}' not found"},
    }


def build_app(mcp: FastMCP) -> FastAPI:
    app = FastAPI(title=f"{mcp.name} – Vercel")

    @app.get("/")
    async def root():
        tools = await _list_tools(mcp)
        return {
            "server": mcp.name,
            "status": "ok",
            "tools": [t["name"] for t in tools],
        }

    @app.get("/health")
    async def health():
        import datetime
        return {"status": "healthy", "timestamp": datetime.datetime.now().isoformat()}

    @app.get("/bridge.py")
    async def serve_bridge():
        path = Path(__file__).parent.parent / "bridge.py"
        if path.exists():
            return PlainTextResponse(path.read_text(), media_type="text/plain")
        return PlainTextResponse("# bridge.py not found", status_code=404)

    @app.get("/install.py")
    async def serve_install(request: Request):
        path = Path(__file__).parent / "install.py"
        if path.exists():
            server_url = f"{request.url.scheme}://{request.url.netloc}"
            content = path.read_text().replace(
                "# INJECTED_SERVER_URL = None",
                f"INJECTED_SERVER_URL = '{server_url}'",
            )
            return PlainTextResponse(content, media_type="text/plain")
        return PlainTextResponse("# install.py not found", status_code=404)

    @app.post("/mcp")
    async def handle_mcp(request: Request):
        if not _check_api_key(request):
            raise HTTPException(status_code=403, detail="Invalid or missing API key")
        try:
            body = await request.body()
            data = json.loads(body.decode())
            response = await _handle_method(
                mcp,
                method=data.get("method"),
                params=data.get("params", {}),
                req_id=data.get("id"),
            )
            return JSONResponse(content=response)
        except json.JSONDecodeError:
            return JSONResponse(
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}},
                status_code=400,
            )
        except Exception as exc:
            return JSONResponse(
                content={"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": f"Internal error: {exc}"}},
                status_code=500,
            )

    return app
