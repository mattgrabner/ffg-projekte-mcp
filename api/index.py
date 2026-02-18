#!/usr/bin/env python3
"""Vercel entry point – exposes the FFG Grants MCP server over HTTP."""

import sys
from pathlib import Path

# Make src/ffg_mcp importable when running as a Vercel serverless function
# (the package is not pip-installed in that environment, but the source is present)
_src = Path(__file__).parent.parent / "src"
if str(_src) not in sys.path:
    sys.path.insert(0, str(_src))

from ffg_mcp.server import mcp
from .mcp_adapter import build_app

app = build_app(mcp)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=3000)
