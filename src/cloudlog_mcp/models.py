"""Pydantic models for tool inputs.

These are surfaced to Claude as the tool's JSON schema, so the docstrings
matter. Date strings are interpreted as UTC.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, Field


class StatsFilter(BaseModel):
    """Common filters shared by every stats_* tool."""

    station_id: Optional[int] = Field(
        default=None,
        description="Cloudlog station profile ID. Omit to use CLOUDLOG_DEFAULT_STATION_ID.",
    )
    since: Optional[str] = Field(
        default=None,
        description="Inclusive lower bound on QSO datetime, ISO date 'YYYY-MM-DD' (UTC).",
    )
    until: Optional[str] = Field(
        default=None,
        description="Inclusive upper bound on QSO datetime, ISO date 'YYYY-MM-DD' (UTC).",
    )
    band: Optional[str] = Field(
        default=None,
        description='Band string like "20m", "40m", "2m". Case-insensitive.',
    )
    mode: Optional[str] = Field(
        default=None,
        description='Mode string like "FT8", "CW", "SSB". Case-insensitive.',
    )


class CallsignLookup(BaseModel):
    callsign: str = Field(description="Full callsign, e.g. K1ABC.")
    band: Optional[str] = Field(default=None, description='Optional band, e.g. "20m".')
    logbook_slug: Optional[str] = Field(
        default=None,
        description="Cloudlog public logbook slug. Omits to use CLOUDLOG_DEFAULT_LOGBOOK_SLUG.",
    )


class GridLookup(BaseModel):
    grid: str = Field(description="Maidenhead grid, 4 or 6 characters (e.g. KN23 or KN23TC).")
    band: Optional[str] = Field(default=None, description='Optional band, e.g. "20m".')
    logbook_slug: Optional[str] = Field(default=None, description="Optional logbook slug.")


class WorkedStatusInput(BaseModel):
    callsign: str = Field(description="Full callsign.")
    band: Optional[str] = Field(default=None, description='Optional band, e.g. "20m".')
    mode: Optional[str] = Field(default=None, description='Optional mode, e.g. "FT8".')
    gridsquare: Optional[str] = Field(default=None, description="Optional 4/6-char Maidenhead grid.")
    logbook_slug: Optional[str] = Field(default=None, description="Optional logbook slug.")


class SearchQsosInput(StatsFilter):
    callsign: Optional[str] = Field(default=None, description="Exact callsign match (case-insensitive).")
    dxcc: Optional[str] = Field(
        default=None,
        description="DXCC entity name substring match (case-insensitive), e.g. 'JAPAN'.",
    )
    grid: Optional[str] = Field(
        default=None,
        description="Grid prefix match — '4-char' or '6-char' starts-with on the gridsquare.",
    )
    limit: int = Field(default=100, ge=1, le=500, description="Max rows to return (capped at 500).")


class RecentQsosInput(StatsFilter):
    limit: int = Field(default=20, ge=1, le=500, description="Number of recent QSOs to return.")


class StatsByModeInput(StatsFilter):
    collapse_modes: bool = Field(
        default=True,
        description='If true, USB/LSB collapse to "SSB". FT8/FT4 stay separate either way.',
    )


class StatsByBandModeInput(StatsByModeInput):
    pass


class GridSummaryInput(StatsFilter):
    per_band: bool = Field(default=False, description="If true, include per-band unique-grid counts.")


class AddQsoInput(BaseModel):
    adif_string: str = Field(description="One or more ADIF QSO records (with EOR markers).")
    station_profile_id: int = Field(description="Cloudlog station profile ID to log under.")
