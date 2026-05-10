# cloudlog-mcp

An [MCP](https://modelcontextprotocol.io/) server that exposes a self-hosted
[Cloudlog](https://github.com/magicbug/Cloudlog) amateur-radio logbook to
Claude. Once registered as a connector, Claude can run live queries against
your logbook — DXCC summaries, per-band breakdowns, "have I worked this
callsign before?" lookups — without you copy-pasting ADIF.

Built and tested against stock Cloudlog `master` (v2.8.x).

> **73 de LZ3RBS.**

## Features

| Tool family | What it does |
| --- | --- |
| `ping`, `list_stations`, `list_logbooks`, `dashboard_stats` | Health + discovery wrappers around `/api/auth`, `/api/station_info`, `/api/logbook_public_slugs_accessible`, `/api/statistics`. |
| `check_callsign_worked`, `check_grid_worked`, `worked_status` | Cheap single-callsign / single-grid lookups. Hit Cloudlog directly, no caching. |
| `stats_summary`, `stats_by_band`, `stats_by_mode`, `stats_by_year`, `stats_by_month`, `stats_by_dxcc`, `stats_by_band_mode`, `dxcc_summary`, `grid_summary`, `recent_qsos`, `search_qsos` | Heavy aggregations over the entire log. Backed by an in-memory pandas DataFrame, refreshed with TTL. |
| `add_qso_adif` *(rw key only)* | Append ADIF QSOs via `/api/qso`. Auto-omitted from the tool surface when the key is read-only. |
| `refresh_log`, `cache_status` | Manual cache control. |

All `stats_*` tools share the filter args `station_id`, `since`, `until`,
`band`, `mode`. Dates are ISO `YYYY-MM-DD` UTC.

## Requirements

- Python 3.11+ (3.12 recommended)
- [uv](https://github.com/astral-sh/uv)
- A Cloudlog instance reachable from this machine, plus an API key
  (`Cloudlog → Account → API Keys`). Read-only is fine for everything except
  `add_qso_adif`.

## Cloudlog compatibility

The connector adapts at startup to whatever the upstream Cloudlog actually
exposes:

| Endpoint | Tools that need it |
| --- | --- |
| `/api/auth`, `/api/station_info`, `/api/logbook_public_slugs_accessible`, `/api/statistics` | `ping`, `list_stations`, `list_logbooks`, `dashboard_stats` |
| `/api/logbook_check_callsign`, `/api/logbook_check_grid`, `/api/logbook_worked_status` | `check_callsign_worked`, `check_grid_worked`, `worked_status` |
| `/api/get_contacts_adif/{key}/{station_id}` | every `stats_*` tool, `recent_qsos`, `search_qsos`, `refresh_log`, `cache_status` |
| `/api/qso` (with `rw` key) | `add_qso_adif` |

`get_contacts_adif` was added to upstream Cloudlog around v2.5. Older installs
and some forks (e.g. early Wavelog) don't have it. **If your install lacks
the endpoint, the connector starts in lookup-only mode** — all `stats_*`
tools are simply not registered, so Claude won't try to call them. `ping`
reports `adif_export_supported: false` in that mode.

To enable the full stats family on an older install, either upgrade Cloudlog
or backport the `get_contacts_adif` controller method into your
`application/controllers/Api.php`.

## Install

```bash
git clone https://github.com/<you>/cloudlog-mcp.git
cd cloudlog-mcp
uv sync --extra dev
cp .env.example .env  # then fill in your values
```

`.env` keys:

```ini
CLOUDLOG_BASE_URL=https://my.cloudlog.example/index.php
CLOUDLOG_API_KEY=cl_xxxxxxxxxxxxxxxx
CLOUDLOG_DEFAULT_STATION_ID=1
CLOUDLOG_DEFAULT_LOGBOOK_SLUG=lz3rbs-main
CLOUDLOG_CACHE_TTL_SECONDS=300
CLOUDLOG_HTTP_TIMEOUT=30
```

`CLOUDLOG_BASE_URL` **must end in `/index.php`** — Cloudlog routes everything
through that entry point.

## Verify against your live Cloudlog

```bash
uv run cloudlog-mcp --probe
# → prints the auth response and station list

uv run cloudlog-mcp --dump-stats
# → fetches the full ADIF for CLOUDLOG_DEFAULT_STATION_ID, prints stats_summary
```

If `--probe` returns HTML, your `CLOUDLOG_BASE_URL` is wrong (it's hitting the
web UI instead of the API). If it returns 401, the key is invalid or
disabled.

## Run as an MCP server

```bash
# STDIO (default — used by Claude Desktop / Claude Code)
uv run cloudlog-mcp

# HTTP (streamable) on :8765, for remote use later
uv run cloudlog-mcp --http --host 127.0.0.1 --port 8765
```

## Register with Claude Desktop

Edit `claude_desktop_config.json` (macOS:
`~/Library/Application Support/Claude/claude_desktop_config.json`,
Windows: `%APPDATA%\Claude\claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "cloudlog": {
      "command": "uv",
      "args": [
        "--directory", "/absolute/path/to/cloudlog-mcp",
        "run", "cloudlog-mcp"
      ],
      "env": {
        "CLOUDLOG_BASE_URL": "https://my.cloudlog.example/index.php",
        "CLOUDLOG_API_KEY": "cl_xxxxxxxxxxxxxxxx",
        "CLOUDLOG_DEFAULT_STATION_ID": "1",
        "CLOUDLOG_DEFAULT_LOGBOOK_SLUG": "lz3rbs-main"
      }
    }
  }
}
```

Restart Claude Desktop. The tools will appear under the `cloudlog` server in
the connectors panel.

## Register with Claude Code

```bash
claude mcp add cloudlog \
  --env CLOUDLOG_BASE_URL=https://my.cloudlog.example/index.php \
  --env CLOUDLOG_API_KEY=cl_xxxxxxxxxxxxxxxx \
  --env CLOUDLOG_DEFAULT_STATION_ID=1 \
  --env CLOUDLOG_DEFAULT_LOGBOOK_SLUG=lz3rbs-main \
  -- uv --directory /absolute/path/to/cloudlog-mcp run cloudlog-mcp
```

## Example prompts (once registered)

- "How many 20m FT8 QSOs do I have for 2025?"
- "Give me a DXCC summary for the last 12 months."
- "Have I worked K1ABC on 40m? What about on FT8?"
- "Show me the band/mode pivot for everything since I started logging."
- "List my 10 most recent CW QSOs in Europe."

## Development

```bash
uv run pytest          # run all tests
uv run pytest -k stats # just the stats tests
```

The fixture at `tests/fixtures/sample.adi` has 20 QSOs across 4 bands, 4
modes, and 11 DXCC entities — enough to lock down the aggregation logic.
Network tests use [`respx`](https://github.com/lundberg/respx); CI never hits
a real Cloudlog instance.

## Design notes

- **STDIO + stderr logging.** STDIO transport reserves stdout for MCP
  protocol frames. All logging goes to stderr.
- **TTL cache, not auto-refresh.** Pulling the full ADIF is the slow part;
  the cache is keyed by `station_id` and re-used across all `stats_*`
  calls. Default TTL is 5 minutes (`CLOUDLOG_CACHE_TTL_SECONDS`).
- **Rights-gated write tool.** `add_qso_adif` is registered only when
  `/api/auth` reports `rights == "rw"`. Read-only keys can't even see the
  tool, let alone call it.
- **API key never leaves the process.** Logs and tool errors are scrubbed
  to `cl_***`. The key lives in `.env` / process env only.

## What this connector does *not* do

- It does **not** support Wavelog or other Cloudlog forks — endpoint shapes
  have diverged.
- It does **not** scrape the web UI. If a feature isn't in the REST API,
  you'll get "not supported by upstream API" and a graceful fallback.
- It does **not** delete QSOs. Cloudlog's API doesn't expose bulk delete and
  this server won't grow that footgun.

## License

MIT.
