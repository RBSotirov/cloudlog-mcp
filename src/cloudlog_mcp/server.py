"""FastMCP server exposing Cloudlog as a tool surface.

Lifecycle:
  * `App.startup()` validates the API key and records `rights` ("r" or "rw").
  * `build_server()` registers read-only tools always; the write-tool
    `add_qso_adif` is registered only when `rights == "rw"` so the LLM
    cannot try to call it on a read-only key.

Logging is forced to **stderr** because STDIO transport uses stdout for
MCP protocol frames — anything else on stdout breaks the connection.
"""
from __future__ import annotations

import argparse
import asyncio
import functools
import inspect
import json
import logging
import sys
from typing import Optional

from fastmcp import FastMCP

from . import stats as stats_mod
from .adif import AdifCache
from .client import CloudlogAuthError, CloudlogClient, CloudlogConfigError, CloudlogError
from .config import Settings, get_settings
from .models import (
    AddQsoInput,
    CallsignLookup,
    GridLookup,
    GridSummaryInput,
    RecentQsosInput,
    SearchQsosInput,
    StatsByBandModeInput,
    StatsByModeInput,
    StatsFilter,
    WorkedStatusInput,
)


def _configure_logging() -> None:
    handler = logging.StreamHandler(stream=sys.stderr)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    )
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    # httpx / httpcore default INFO logging echoes the full request URL,
    # which embeds the API key for Cloudlog's GET endpoints. Silence them
    # so the key never lands in stderr. (CLAUDE.md: "Never echo the API
    # key — not in logs, not in error messages, not in tool outputs.")
    for name in ("httpx", "httpcore", "httpcore.http11", "httpcore.connection"):
        logging.getLogger(name).setLevel(logging.WARNING)


log = logging.getLogger("cloudlog_mcp")


class App:
    """Bundle of long-lived state shared across tool calls."""

    def __init__(self, settings: Optional[Settings] = None):
        self.settings = settings or get_settings()
        self.client = CloudlogClient(self.settings)
        self.cache = AdifCache(self.client, self.settings.cache_ttl_seconds)
        self.rights: str = "r"
        # Older Cloudlog installs lack /api/get_contacts_adif. We probe at
        # startup and gate every stats_* tool on this flag so Claude only
        # sees tools that will actually work.
        self.adif_available: bool = False

    async def startup(self) -> None:
        auth = await self.client.auth()
        self.rights = (auth.get("rights") or "r").lower()
        log.info("auth ok rights=%s", self.rights)

        try:
            self.adif_available = await self.client.probe_adif_export(
                self.settings.default_station_id
            )
        except Exception as e:
            # Don't fail startup just because the probe blew up — we just
            # treat ADIF as unavailable and let lookup tools work.
            log.warning("ADIF probe failed: %s", e)
            self.adif_available = False
        log.info(
            "adif_export %s (station_id=%s)",
            "available" if self.adif_available else "NOT available — stats_* tools disabled",
            self.settings.default_station_id,
        )

    async def shutdown(self) -> None:
        await self.client.aclose()

    def station_id(self, override: Optional[int]) -> int:
        return int(override) if override else self.settings.default_station_id

    def logbook_slug(self, override: Optional[str]) -> str:
        slug = override or self.settings.default_logbook_slug
        if not slug:
            raise ValueError(
                "No logbook slug supplied and CLOUDLOG_DEFAULT_LOGBOOK_SLUG is empty"
            )
        return slug

    async def get_df(self, station_id: Optional[int]):
        return await self.cache.get(self.station_id(station_id))


def _filter_kwargs(f: StatsFilter) -> dict:
    return {
        "since": f.since,
        "until": f.until,
        "band": f.band,
        "mode": f.mode,
    }


def _safe_call(label: str):
    """Decorator that turns CloudlogError into a clean dict for the LLM.

    Preserves the inner function's signature so FastMCP can introspect it
    for the tool schema (it rejects *args wrappers).
    """

    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(**kwargs):
            try:
                return await fn(**kwargs)
            except CloudlogAuthError as e:
                log.warning("%s: auth error: %s", label, e)
                return {"error": "authentication failed", "detail": str(e)}
            except CloudlogConfigError as e:
                log.warning("%s: config error: %s", label, e)
                return {"error": "cloudlog misconfigured", "detail": str(e)}
            except CloudlogError as e:
                log.warning("%s: cloudlog error: %s", label, e)
                return {"error": "cloudlog error", "detail": str(e)}
            except ValueError as e:
                return {"error": "invalid input", "detail": str(e)}

        # Force the wrapper's reported signature to match the wrapped fn so
        # FastMCP's introspection sees the real (kw-only) parameters.
        wrapper.__signature__ = inspect.signature(fn)
        return wrapper

    return deco


def build_server(app: App) -> FastMCP:
    mcp = FastMCP("cloudlog")

    # ---- discovery / health ---------------------------------------------

    @mcp.tool
    @_safe_call("ping")
    async def ping() -> dict:
        """Verify the API key works against Cloudlog. Returns rights ('r' or 'rw'),
        the auth status, the count of station profiles visible to this key, and
        whether the ADIF-export endpoint is supported on this Cloudlog install.
        If `adif_export_supported` is false, the heavy stats_* tools are not
        registered — only direct lookup tools (check_callsign_worked,
        worked_status, dashboard_stats, etc.) will be available."""
        auth = await app.client.auth()
        stations = await app.client.station_info()
        return {
            "status": auth.get("status"),
            "rights": auth.get("rights"),
            "station_count": len(stations),
            "adif_export_supported": app.adif_available,
        }

    @mcp.tool
    @_safe_call("list_stations")
    async def list_stations() -> dict:
        """List station profiles for this API key (id, callsign, gridsquare, active flag).
        A station profile is the unit Cloudlog filters logs by."""
        stations = await app.client.station_info()
        return {"stations": stations}

    @mcp.tool
    @_safe_call("list_logbooks")
    async def list_logbooks() -> dict:
        """List logbooks accessible to this API key, including their public slugs.
        The slug is required for callsign / grid / worked-status lookups."""
        books = await app.client.logbook_public_slugs_accessible()
        return {"logbooks": books}

    @mcp.tool
    @_safe_call("dashboard_stats")
    async def dashboard_stats() -> dict:
        """Return Cloudlog's built-in dashboard counters (today / month / year QSO
        counts and similar)."""
        return await app.client.statistics()

    # ---- quick lookups (hit Cloudlog directly) --------------------------

    @mcp.tool
    @_safe_call("check_callsign_worked")
    async def check_callsign_worked(input: CallsignLookup) -> dict:
        """Has this callsign been worked before, optionally filtered by band?
        Cheap — does not load the full ADIF cache. Use this for quick 'have I worked
        K1ABC on 20m?' style questions."""
        slug = app.logbook_slug(input.logbook_slug)
        return await app.client.check_callsign(input.callsign, slug, input.band)

    @mcp.tool
    @_safe_call("check_grid_worked")
    async def check_grid_worked(input: GridLookup) -> dict:
        """Has this Maidenhead grid been worked before, optionally filtered by band?
        Useful for VUCC tracking."""
        slug = app.logbook_slug(input.logbook_slug)
        return await app.client.check_grid(input.grid, slug, input.band)

    @mcp.tool
    @_safe_call("worked_status")
    async def worked_status(input: WorkedStatusInput) -> dict:
        """Comprehensive worked + LoTW/QSL confirmation breakdown for a callsign.
        The richest single-call lookup — combines worked-before, confirmed-by-mode,
        and confirmed-by-band info. Filterable by band/mode/grid."""
        slug = app.logbook_slug(input.logbook_slug)
        return await app.client.worked_status(
            input.callsign, slug, input.band, input.mode, input.gridsquare
        )

    # ---- heavy lookups (cached ADIF) ------------------------------------
    # Only register these if Cloudlog actually exposes /api/get_contacts_adif.
    # Older installs and some forks lack the endpoint entirely; in that case
    # the stats_* tools would all fail, so we hide them from the LLM rather
    # than letting it try and get back errors.

    if app.adif_available:
        @mcp.tool
        @_safe_call("stats_summary")
        async def stats_summary(input: StatsFilter) -> dict:
            """Top-level totals: total QSOs, unique callsigns, unique DXCCs, unique grids,
            and the date range covered. Apply filters to scope it (e.g. 'since=2025-01-01')."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_summary(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("stats_by_band")
        async def stats_by_band(input: StatsFilter) -> dict:
            """QSO count grouped by band, sorted descending. Filterable by date/mode."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_band(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("stats_by_mode")
        async def stats_by_mode(input: StatsByModeInput) -> dict:
            """QSO count grouped by mode. By default USB/LSB collapse to 'SSB'; FT8 and
            FT4 always stay separate. Set collapse_modes=False to keep submodes split."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_mode(
                df, collapse_modes=input.collapse_modes, **_filter_kwargs(input)
            )

        @mcp.tool
        @_safe_call("stats_by_year")
        async def stats_by_year(input: StatsFilter) -> dict:
            """QSO count grouped by year (UTC). Useful for activity timelines."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_year(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("stats_by_month")
        async def stats_by_month(input: StatsFilter) -> dict:
            """QSO count grouped by year-month (UTC), sorted chronologically."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_month(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("stats_by_dxcc")
        async def stats_by_dxcc(input: StatsFilter) -> dict:
            """QSO count grouped by DXCC entity (country) name, sorted descending."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_dxcc(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("stats_by_band_mode")
        async def stats_by_band_mode(input: StatsByBandModeInput) -> dict:
            """Pivot table: rows = band, columns = mode. Same collapse_modes flag as
            stats_by_mode. Empty cells are omitted from the output."""
            df = await app.get_df(input.station_id)
            return stats_mod.stats_by_band_mode(
                df, collapse_modes=input.collapse_modes, **_filter_kwargs(input)
            )

        @mcp.tool
        @_safe_call("dxcc_summary")
        async def dxcc_summary(input: StatsFilter) -> dict:
            """DXCC-chart-style summary: per entity, worked / confirmed-LoTW /
            confirmed-any (LoTW or paper QSL or eQSL). Sorted by worked count."""
            df = await app.get_df(input.station_id)
            return stats_mod.dxcc_summary(df, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("grid_summary")
        async def grid_summary(input: GridSummaryInput) -> dict:
            """Unique 4-character grids worked. With per_band=True also returns the
            per-band breakdown (VUCC-style)."""
            df = await app.get_df(input.station_id)
            return stats_mod.grid_summary(
                df, per_band=input.per_band, **_filter_kwargs(input)
            )

        @mcp.tool
        @_safe_call("recent_qsos")
        async def recent_qsos(input: RecentQsosInput) -> dict:
            """Most recent N QSOs (default 20, max 500), newest first. Each entry includes
            callsign, UTC datetime, band, mode, frequency, grid, country, and confirmations."""
            df = await app.get_df(input.station_id)
            return stats_mod.recent_qsos(df, limit=input.limit, **_filter_kwargs(input))

        @mcp.tool
        @_safe_call("search_qsos")
        async def search_qsos(input: SearchQsosInput) -> dict:
            """Filter QSOs by any combination of callsign (exact), dxcc (substring),
            grid (prefix), date range, band, mode. Capped at 500 rows; truncated=true
            flags when more matched than were returned."""
            df = await app.get_df(input.station_id)
            return stats_mod.search_qsos(
                df,
                callsign=input.callsign,
                dxcc=input.dxcc,
                grid=input.grid,
                limit=input.limit,
                **_filter_kwargs(input),
            )

        @mcp.tool
        @_safe_call("refresh_log")
        async def refresh_log(station_id: Optional[int] = None) -> dict:
            """Invalidate the cached ADIF DataFrame so the next stats_* call re-fetches
            from Cloudlog. Pass station_id to refresh just one station, or omit to
            clear all entries."""
            app.cache.invalidate(station_id)
            return {"status": "cache cleared", "station_id": station_id}

        @mcp.tool
        async def cache_status() -> dict:
            """Report the current ADIF cache: TTL, entries with QSO counts and ages."""
            return app.cache.status()
    else:
        log.info(
            "ADIF export not available on this Cloudlog — skipping stats_* / "
            "refresh_log / cache_status registration"
        )

    # ---- write tool (rights-gated) --------------------------------------

    if app.rights == "rw":
        @mcp.tool
        @_safe_call("add_qso_adif")
        async def add_qso_adif(input: AddQsoInput) -> dict:
            """Append one or more QSOs (raw ADIF string) to a Cloudlog station
            profile. Requires a read/write API key. Cache is invalidated on success
            so subsequent stats reflect the new entry."""
            res = await app.client.add_qso_adif(input.adif_string, input.station_profile_id)
            app.cache.invalidate(input.station_profile_id)
            return res
    else:
        log.info("read-only key: omitting add_qso_adif tool from registry")

    return mcp


# -- CLI ---------------------------------------------------------------------


async def _probe(app: App) -> None:
    auth = await app.client.auth()
    stations = await app.client.station_info()
    print(json.dumps({"auth": auth, "stations": stations}, indent=2, default=str))


async def _dump_stats(app: App, station_id: Optional[int]) -> None:
    sid = app.station_id(station_id)
    if not await app.client.probe_adif_export(sid):
        print(json.dumps({
            "error": "ADIF export not supported by this Cloudlog install",
            "hint": (
                "/api/get_contacts_adif/{key}/{station_id} returns 404 or HTML "
                "on this server. Upgrade Cloudlog to a version that ships the "
                "endpoint, or run the connector in lookup-only mode."
            ),
            "station_id": sid,
        }, indent=2))
        return
    df = await app.cache.get(sid)
    print(json.dumps(stats_mod.stats_summary(df), indent=2, default=str))


def main() -> None:
    parser = argparse.ArgumentParser(prog="cloudlog-mcp")
    parser.add_argument("--probe", action="store_true",
                        help="Hit /api/auth + /api/station_info, print result, exit.")
    parser.add_argument("--dump-stats", action="store_true",
                        help="Fetch ADIF, print stats_summary, exit.")
    parser.add_argument("--station-id", type=int, default=None,
                        help="Override station id for --dump-stats.")
    parser.add_argument("--http", action="store_true",
                        help="Run streamable-HTTP transport on :8765 instead of STDIO.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    _configure_logging()
    app = App()

    if args.probe or args.dump_stats:
        async def _one_off():
            try:
                if args.probe:
                    await _probe(app)
                else:
                    await _dump_stats(app, args.station_id)
            finally:
                await app.shutdown()
        asyncio.run(_one_off())
        return

    asyncio.run(app.startup())
    mcp = build_server(app)

    try:
        if args.http:
            mcp.run(transport="streamable-http", host=args.host, port=args.port)
        else:
            mcp.run()  # STDIO
    finally:
        asyncio.run(app.shutdown())


if __name__ == "__main__":
    main()
