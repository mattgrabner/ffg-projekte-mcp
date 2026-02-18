#!/usr/bin/env python3
"""Vercel entry point – exposes the FFG Grants MCP server over HTTP."""

from ffg_mcp.server import mcp
from .mcp_adapter import build_app

app = build_app(mcp)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=3000)
