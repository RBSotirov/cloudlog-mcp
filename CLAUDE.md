# CLAUDE.md — Cloudlog MCP Connector

## Project goal

Build an **MCP (Model Context Protocol) server** that exposes my self-hosted [Cloudlog](https://github.com/magicbug/Cloudlog) (amateur radio logbook, callsign **LZ3RBS**) as a set of tools Claude can call directly. Once running, I'll register it with Claude.ai (custom connector) so when I ask things like *"колко 20m FT8 QSO-та имам за 2025?"* or *"give me a DXCC summary for the last 12 months"*, Claude can pull live data from my logbook and run the stats — instead of me copy-pasting ADIF.

## Stack (use this — don't pick something else)

- **Language:** Python 3.11+
- **MCP framework:** [`fastmcp`](https://github.com/jlowin/fastmcp) (the modern one, based on the official `mcp` SDK)
- **HTTP client:** `httpx` (async)
- **ADIF parser:** `adif-io` (or `adif_file`) — pick whichever has cleaner field access; ADIF parsing is the hardest part, don't hand-roll it
- **Stats:** `pandas` for groupby/aggregations on parsed ADIF
- **Transport:** STDIO (so Claude Desktop / Claude Code / any MCP-compatible client can spawn it). Also expose an optional HTTP/SSE transport behind a flag, for remote use later.
- **Config:** `.env` via `python-dotenv`. Never hardcode keys, never log them.
- **Package manager:** `uv` (fast, modern). `pyproject.toml`, no `requirements.txt`.

## Repo layout

```
cloudlog-mcp/
├── pyproject.toml
├── README.md
├── .env.example
├── .gitignore                # MUST include .env, *.adi, *.adif, .cache/
├── src/cloudlog_mcp/
│   ├── __init__.py
│   ├── server.py             # FastMCP server + tool registrations
│   ├── client.py             # CloudlogClient: thin async wrapper over the REST API
│   ├── adif.py               # ADIF fetch + parse + cache to a DataFrame
│   ├── stats.py              # All aggregation functions (pure, take a DataFrame)
│   ├── models.py             # Pydantic models for tool inputs/outputs
│   └── config.py             # Settings via pydantic-settings
└── tests/
    ├── test_client.py        # mock httpx
    ├── test_adif.py          # use a small fixture .adi file
    └── test_stats.py         # snapshot-style tests on the fixture
```

## Configuration (`.env`)

```
CLOUDLOG_BASE_URL=https://my.cloudlog.example/index.php
CLOUDLOG_API_KEY=cl_xxxxxxxxxxxxxxxx
CLOUDLOG_DEFAULT_STATION_ID=1
CLOUDLOG_DEFAULT_LOGBOOK_SLUG=lz3rbs-main
CLOUDLOG_CACHE_TTL_SECONDS=300
CLOUDLOG_HTTP_TIMEOUT=30
```

`CLOUDLOG_BASE_URL` always ends with `/index.php` (Cloudlog routes everything through it). The client builds endpoints as `{base_url}/api/{endpoint}/...`.

## Cloudlog REST API — what we actually use

Cloudlog has two API auth styles depending on the endpoint:

1. **Key in URL path** (read-style GETs): `GET {base}/api/{endpoint}/{api_key}`
2. **Key in JSON body** (POST): `POST {base}/api/{endpoint}` with `{"key": "...", ...}`

### Endpoints to wrap in `client.py`

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/auth/{key}` | Validate key, returns rights (`r` = read-only, `rw` = read/write). Call once on startup. |
| GET | `/api/statistics/{key}` | Dashboard stats for the active station profile (today/month/year QSO counts etc). |
| GET | `/api/station_info/{key}` | List station profiles for the key owner (id, callsign, gridsquare, active). |
| GET | `/api/logbook_public_slugs/{key}` | List logbooks owned by the key user, with their public slugs. |
| GET | `/api/logbook_public_slugs_accessible/{key}` | Same + shared logbooks. |
| GET | `/api/get_contacts_adif/{key}/{station_id}` | **The big one.** Returns full ADIF for a station profile. This is how we get raw QSOs for arbitrary stats. |
| POST | `/api/logbook_check_callsign` | Body: `{key, logbook_public_slug, callsign, band?}` → was this callsign worked? |
| POST | `/api/logbook_check_grid` | Body: `{key, logbook_public_slug, grid, band?}` → was this grid worked? |
| POST | `/api/logbook_check_country` | Body: `{key, logbook_public_slug, callsign, type?, band?, mode?}` → worked-before + confirmation status by mode. |
| POST | `/api/logbook_worked_status` | Body: `{key, logbook_public_slug, callsign, band?, mode?, gridsquare?}` → comprehensive worked + LoTW/QSL confirmation breakdown. |
| POST | `/api/qso` | Add ADIF QSO(s). **Read/write key required.** Don't call from a "read" tool. |

### Auth response handling

- HTTP 401 → invalid/missing/disabled key. Surface a clean error to the LLM, don't retry.
- HTTP 200 with `{"status": "valid", "rights": "rw"}` → good.
- Treat anything that returns HTML (Cloudlog redirecting to a login page) as a config error — base URL is wrong. Detect by `Content-Type`.

## ADIF strategy — this is the heart of the connector

Cloudlog's `/api/statistics/` endpoint is limited (just dashboard counters). For anything richer — *"per-band breakdown of FT8 QSOs in 2025 grouped by DXCC entity"* — we need the raw log.

**Approach:**

1. Fetch ADIF once via `get_contacts_adif`, parse to a `pandas.DataFrame`, cache in memory with TTL = `CLOUDLOG_CACHE_TTL_SECONDS`.
2. All `stats_*` tools operate on the cached DataFrame. No re-fetch per tool call.
3. Provide a `refresh_log` tool to manually invalidate the cache.
4. ADIF fields are case-insensitive in the spec but Cloudlog emits uppercase — normalize column names to lowercase on parse.

Key columns the stats functions need (after normalization): `call`, `qso_date`, `time_on`, `band`, `mode`, `submode`, `freq`, `gridsquare`, `country`, `dxcc`, `cqz`, `ituz`, `state`, `cnty`, `prop_mode`, `sat_name`, `lotw_qsl_rcvd`, `qsl_rcvd`, `eqsl_qsl_rcvd`. If a field is missing, handle gracefully — old log entries won't have everything.

`qso_date` + `time_on` → parse to a `datetime64[ns, UTC]` column called `qso_datetime`. All date filtering uses this.

## MCP tools to expose

Each tool is registered with `@mcp.tool()` and has a clear description (the LLM reads these). Inputs are Pydantic models, outputs are JSON-serializable dicts.

### Discovery / health
- **`ping`** — verify the API key works. Returns `{rights, base_url, station_count}`.
- **`list_stations`** — wraps `station_info`. Returns id, callsign, grid, active flag.
- **`list_logbooks`** — wraps `logbook_public_slugs_accessible`.

### Quick lookups (cheap, hit Cloudlog directly)
- **`check_callsign_worked(callsign, band?, logbook_slug?)`** — wraps `logbook_check_callsign`.
- **`check_grid_worked(grid, band?, logbook_slug?)`** — wraps `logbook_check_grid`.
- **`worked_status(callsign, band?, mode?, gridsquare?, logbook_slug?)`** — wraps `logbook_worked_status`. The richest single-call lookup.
- **`dashboard_stats()`** — wraps `/api/statistics/`. Today/month/year totals.

### Heavy lookups (use cached ADIF DataFrame)
All take optional `station_id`, `since` (ISO date), `until` (ISO date), `band`, `mode`. None required — sensible defaults.

- **`stats_summary(...)`** — total QSOs, unique callsigns, unique DXCCs, unique grids, date range covered.
- **`stats_by_band(...)`** — count per band, sorted desc.
- **`stats_by_mode(...)`** — count per mode (group submodes under main mode: FT8/FT4 stay separate, USB/LSB collapse to SSB — make this a flag `collapse_modes: bool = True`).
- **`stats_by_year(...)`** / **`stats_by_month(...)`** — time-series counts.
- **`stats_by_dxcc(...)`** — count per DXCC entity. Include 2-letter country code if available.
- **`stats_by_band_mode(...)`** — pivot: rows = band, cols = mode.
- **`dxcc_summary(...)`** — worked / confirmed (LoTW) / confirmed (any) per band, like a DXCC chart.
- **`grid_summary(...)`** — unique grids worked, optionally per band (VUCC-style).
- **`recent_qsos(limit=20, ...)`** — most recent N QSOs, full detail.
- **`search_qsos(callsign?, dxcc?, grid?, ...)`** — flexible filter, returns a list capped at e.g. 200 rows.

### Write tools (gated)
- **`add_qso_adif(adif_string, station_profile_id)`** — wraps POST `/api/qso`. **Only register this tool if the key has `rw` rights** (check at startup). If only `r`, omit it from the tool list so the LLM can't try it.

## Tool design rules

1. **Descriptions matter.** The docstring is what the LLM sees when deciding whether to call the tool. Be precise about what the tool does and what each parameter means. Mention units (band as "20m" not "14"; date as ISO `YYYY-MM-DD` UTC).
2. **No hidden state.** A tool should be safe to call standalone.
3. **Error messages are LLM-readable.** Return `{"error": "no QSOs match filter", "hint": "try widening the date range"}` rather than raising. Reserve exceptions for genuinely unrecoverable cases (network down, bad API key).
4. **Cap output sizes.** `recent_qsos` and `search_qsos` must clamp `limit` to ≤ 500. Truncating is fine; mention it in the response (`"truncated": true`).
5. **Never echo the API key** — not in logs, not in error messages, not in tool outputs.
6. **All datetimes are UTC.** Don't do timezone math in tools; if I want local time I'll ask.

## Caching

- In-process `dict` keyed by `station_id` → `(fetched_at, dataframe)`.
- TTL from env. On cache miss, fetch + parse + store.
- `refresh_log(station_id?)` tool clears the entry.
- ADIF fetch can be slow (full log) — log fetch duration at INFO level.

## Logging

- `structlog` or stdlib `logging` configured to write **stderr only** (STDIO transport uses stdout for MCP messages — anything on stdout breaks the protocol). This is non-negotiable.
- Log levels: INFO for tool calls (tool name + non-sensitive args), DEBUG for HTTP requests, ERROR for failures.
- Redact the API key everywhere. A simple `repr` filter that replaces it with `cl_***` is fine.

## Tests

- Use `pytest` + `pytest-asyncio` + `respx` (httpx mocking).
- Fixture: a small ADIF file in `tests/fixtures/sample.adi` with ~20 QSOs covering 3 bands, 3 modes, 5 DXCCs, both LoTW-confirmed and unconfirmed entries.
- Each `stats_*` function gets a deterministic test against the fixture.
- Don't make real network calls in CI.

## Running locally

```bash
uv sync
cp .env.example .env  # fill in
uv run cloudlog-mcp           # STDIO mode (default)
uv run cloudlog-mcp --http    # HTTP/SSE on :8765 (optional)
```

## Claude Desktop / Claude Code registration

`README.md` must include the exact JSON snippet for `claude_desktop_config.json` (and the equivalent for Claude Code), with placeholders for `CLOUDLOG_BASE_URL` and `CLOUDLOG_API_KEY`. Example block:

```json
{
  "mcpServers": {
    "cloudlog": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/cloudlog-mcp", "run", "cloudlog-mcp"],
      "env": {
        "CLOUDLOG_BASE_URL": "https://my.cloudlog.example/index.php",
        "CLOUDLOG_API_KEY": "cl_xxxxxxxxxxxxxxxx"
      }
    }
  }
}
```

## Build order — please follow this

Don't try to build everything at once. Land it in this order, with a passing test at each step:

1. `config.py` + `client.py` with just `auth()` and `station_info()`. Verify against my real Cloudlog by running `uv run cloudlog-mcp --probe`.
2. ADIF fetch + parse to DataFrame. Single CLI command `--dump-stats` that prints `stats_summary` output. No MCP yet.
3. Wire up FastMCP, expose `ping`, `list_stations`, `dashboard_stats`. Test via STDIO with the `mcp` CLI inspector.
4. Add cached ADIF + the `stats_*` family.
5. Add the lookup wrappers (`check_callsign_worked`, `worked_status`, etc).
6. Add `add_qso_adif` gated on `rw`.
7. README + config snippets + a screenshot/asciinema of a Claude session calling tools.

## Things to NOT do

- Don't store the API key anywhere except `.env` and process env. No config files committed, no caching to disk.
- Don't write any tool that bulk-deletes QSOs. Cloudlog's API doesn't expose that anyway, and I don't want a footgun.
- Don't auto-refresh the cache on every tool call — that hammers Cloudlog. Respect TTL.
- Don't pull from forks of Cloudlog (e.g. Wavelog) — APIs have diverged. Target stock Cloudlog only, current `master` (v2.8.x as of 2026).
- Don't try to scrape the Cloudlog web UI. If something isn't in the REST API, surface it as "not supported by upstream API" and move on.

## When in doubt

- Check the source: `application/controllers/Api.php` in the Cloudlog repo is the source of truth for endpoint behavior, not the wiki.
- ADIF spec: <https://www.adif.org/> — when a field is ambiguous, the spec wins.
- If an endpoint returns something the wiki didn't document, log it and adapt — Cloudlog's REST API has grown organically and the wiki lags.
