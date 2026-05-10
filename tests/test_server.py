"""Tests around tool registration: which tools appear depending on the
key's rights and whether the ADIF endpoint is available."""
from __future__ import annotations

import pytest

from cloudlog_mcp.server import App, build_server


pytestmark = pytest.mark.asyncio


async def _tools(app: App) -> set[str]:
    mcp = build_server(app)
    return {t.name for t in await mcp.list_tools()}


async def test_tools_when_adif_available_and_rw(settings):
    app = App(settings)
    app.rights = "rw"
    app.adif_available = True
    names = await _tools(app)
    # Lookups
    assert {"ping", "list_stations", "list_logbooks", "dashboard_stats"} <= names
    assert {"check_callsign_worked", "check_grid_worked", "worked_status"} <= names
    # Stats family
    assert {
        "stats_summary", "stats_by_band", "stats_by_mode", "stats_by_year",
        "stats_by_month", "stats_by_dxcc", "stats_by_band_mode", "dxcc_summary",
        "grid_summary", "recent_qsos", "search_qsos",
        "refresh_log", "cache_status",
    } <= names
    # Write tool gated on rw.
    assert "add_qso_adif" in names


async def test_tools_when_adif_unavailable_read_only(settings):
    app = App(settings)
    app.rights = "r"
    app.adif_available = False
    names = await _tools(app)
    # Lookups still work.
    assert {"ping", "list_stations", "list_logbooks", "dashboard_stats"} <= names
    assert {"check_callsign_worked", "check_grid_worked", "worked_status"} <= names
    # Every stats/cache tool should be hidden.
    forbidden = {
        "stats_summary", "stats_by_band", "stats_by_mode", "stats_by_year",
        "stats_by_month", "stats_by_dxcc", "stats_by_band_mode", "dxcc_summary",
        "grid_summary", "recent_qsos", "search_qsos",
        "refresh_log", "cache_status",
    }
    assert names.isdisjoint(forbidden)
    # And no write tool on a read-only key.
    assert "add_qso_adif" not in names


async def test_tools_when_adif_unavailable_rw(settings):
    """Edge case: rw key on an old Cloudlog. add_qso_adif should still register,
    but stats_* should not."""
    app = App(settings)
    app.rights = "rw"
    app.adif_available = False
    names = await _tools(app)
    assert "add_qso_adif" in names
    assert "stats_summary" not in names
    assert "refresh_log" not in names
