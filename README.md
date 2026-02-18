# FFG Grants MCP Server

**FFG (Österreichische Forschungsförderungsgesellschaft / Austrian Research Promotion Agency)** is Austria's primary public agency for funding applied research, development, and innovation. It publishes dozens of open grant calls at any given time, covering topics from digitalisation and AI to climate, mobility, and life sciences — targeting startups, SMEs, universities, and large enterprises alike.

Navigating that landscape is genuinely painful: the Austrian grants jungle is vast, the FFG website requires manual filter clicking, and finding the right call for your specific project or organisation takes time most founders and researchers don't have.

This MCP server is a lightweight tool to cut through that friction. It exposes FFG's live grant data directly inside your AI assistant (Cursor, Claude Desktop, etc.), so you can ask plain-language questions and get relevant, up-to-date results — without leaving your workflow.

MCP server that exposes **FFG grants** from [ffg.at/foerderungen](https://www.ffg.at/foerderungen). Users can list filters, search grants by keyword and filters, fetch grant details, and get suggestions based on a short profile or project idea.

## Requirements

- Python 3.12+
- [uv](https://docs.astral.sh/uv/) (recommended) or pip

## Install

```bash
cd ffg-projekte-mcp
uv sync
```

## Run the server

```bash
uv run ffg-mcp
```

Or via the script entry point:

```bash
uv run main
```

The server uses **stdio** transport (reads/writes JSON-RPC on stdin/stdout). Do not use it interactively in a terminal; connect an MCP client (e.g. Cursor or Claude Desktop).

## MCP tools

| Tool | Description |
|------|-------------|
| `get_available_filters` | List filter dimensions and options (scope, topic, target group, sponsor) for use with `search_grants`. Results cached for 1 hour. |
| `search_grants` | Search grants with optional keyword, scope, topic IDs (comma-separated for multi-topic), target group, sponsor, open-only filter, and `closing_within_days` deadline filter. |
| `get_grants_closing_soon` | Return open grants sorted by deadline, closing within the next N days (default 30). Ideal for finding actionable calls. |
| `get_grant_details` | Fetch full content of a single grant page (URL or path). |
| `suggest_grants` | Free-text profile or project description → dynamic filter resolution using live FFG data + search. Shows which filters were inferred. Returns matching open grants. |

## Configure in Cursor

1. Open Cursor settings (or the project's MCP configuration).
2. Add the FFG server to `mcpServers`:

```json
{
  "mcpServers": {
    "ffg-grants": {
      "command": "uv",
      "args": [
        "--directory",
        "/ABSOLUTE/PATH/TO/ffg-projekte-mcp",
        "run",
        "ffg-mcp"
      ]
    }
  }
}
```

Use the **absolute path** to the `ffg-projekte-mcp` directory. On macOS/Linux you can get it with `pwd` in the project folder.

If `uv` is not on your PATH, use the full path to the `uv` executable (e.g. from `which uv`).

## Configure in Claude Desktop

Same as Cursor: add the same `ffg-grants` entry to the `mcpServers` object in:

- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`

Then restart Claude Desktop.

## Example prompts (for the agent/user)

- "What grants are there for SMEs in digitalisation?"
- "List open national grants."
- "I'm a university doing AI research – which grants fit?"
- "Suggest grants for my startup working on climate tech and mobility."
- "Which open grants close in the next 2 weeks?"
- "Show me grants closing within 60 days in the energy topic."
- "Tell me more about this grant: [paste URL]."

## Project layout

- `src/ffg_mcp/` – package
  - `server.py` – FastMCP server and tool handlers
  - `scraper.py` – HTTP fetch (shared client, TTL cache), URL building, HTML parsing (listing + detail)
  - `suggest.py` – dynamic profile → search params resolver (fetches live filter IDs)
  - `models.py` – dataclasses for Grant, FilterOption, FilterDimension
- `docs/DISCOVERY.md` – URL parameters and HTML selectors (discovery notes)
- `main.py` – entry point that runs the server

## License

Use and adapt as needed for your environment.
