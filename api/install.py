#!/usr/bin/env python3
"""
FFG Grants MCP Installer
Configures Claude Desktop and Cursor to connect to the remote MCP server via the bridge.
"""

import json
import os
import platform
import sys
from pathlib import Path
from urllib.parse import urlparse

# INJECTED_SERVER_URL = None


def get_server_url() -> str:
    injected = globals().get("INJECTED_SERVER_URL")
    if injected:
        return injected
    if len(sys.argv) >= 2:
        return sys.argv[1].rstrip("/")
    print("Enter the deployed server URL (e.g. https://ffg-grants.vercel.app):")
    while True:
        url = input("Server URL: ").strip()
        if url:
            if not url.startswith(("http://", "https://")):
                url = "https://" + url
            return url.rstrip("/")
        print("Please enter a valid URL.")


def get_api_key() -> str | None:
    print("Optional: API key for authentication (leave empty to skip):")
    key = input("API Key: ").strip()
    return key or None


def get_config_paths() -> tuple[Path, Path]:
    system = platform.system()
    if system == "Darwin":
        claude = Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
        cursor = Path.home() / ".cursor/mcp.json"
    elif system == "Windows":
        appdata = os.environ.get("APPDATA", "")
        claude = Path(appdata) / "Claude/claude_desktop_config.json"
        cursor = Path.home() / ".cursor/mcp.json"
    else:
        claude = Path.home() / ".config/Claude/claude_desktop_config.json"
        cursor = Path.home() / ".cursor/mcp.json"
    return claude, cursor


def load_config(path: Path) -> dict:
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, IOError):
            print(f"Warning: could not read {path}, starting fresh")
    return {"mcpServers": {}}


def save_config(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2))


def uv_path() -> str:
    for p in ["/opt/homebrew/bin/uv", "/usr/local/bin/uv", "uv"]:
        if Path(p).exists() or p == "uv":
            return p
    return "uv"


def server_name_from_url(url: str) -> str:
    hostname = urlparse(url).hostname or "unknown"
    if hostname.endswith(".vercel.app"):
        return hostname[: -len(".vercel.app")]
    return hostname.replace(".", "_").replace("-", "_")


def install(config_path: Path, server_url: str, bridge_url: str, name: str, api_key: str | None) -> bool:
    config = load_config(config_path)
    config.setdefault("mcpServers", {})
    entry: dict = {
        "command": uv_path(),
        "args": ["run", "--with", "mcp>=1.0.0", bridge_url, server_url],
    }
    if api_key:
        entry["env"] = {"MCP_API_KEY": api_key}
    config["mcpServers"][name] = entry
    save_config(config_path, config)
    return True


def main() -> None:
    server_url = get_server_url()
    bridge_url = f"{server_url}/bridge.py"
    api_key = get_api_key()
    name = server_name_from_url(server_url)

    print(f"\nInstalling '{name}' MCP server")
    print(f"  Server : {server_url}")
    print(f"  Bridge : {bridge_url}")
    print(f"  API key: {'(set)' if api_key else '(none)'}\n")

    while True:
        ans = input("Proceed? (y/n): ").strip().lower()
        if ans in ("y", "yes"):
            break
        if ans in ("n", "no"):
            print("Cancelled.")
            sys.exit(0)

    claude_cfg, cursor_cfg = get_config_paths()

    for label, path in [("Claude Desktop", claude_cfg), ("Cursor", cursor_cfg)]:
        if label == "Cursor" and not path.parent.exists():
            print(f"• {label}: config dir not found, skipping")
            continue
        try:
            install(path, server_url, bridge_url, name, api_key)
            print(f"✓ {label}: {path}")
        except Exception as exc:
            print(f"✗ {label}: {exc}")

    print("\nDone. Restart your client(s) to activate the MCP server.")


if __name__ == "__main__":
    main()
