"""ADIF fetch + parse + in-process TTL cache.

The Cloudlog `/api/statistics` endpoint only returns dashboard counters,
which is not enough for arbitrary stats queries. The strategy is:

  1. Pull the entire log via `/api/get_contacts_adif/<key>/<station_id>`.
  2. Parse to a `pandas.DataFrame` with normalised lowercase columns and a
     UTC `qso_datetime` column derived from `qso_date` + `time_on`.
  3. Cache the DataFrame in memory keyed by `station_id`, with a
     monotonic-clock TTL.
  4. Every `stats_*` tool reads from cache; only `refresh_log` (or TTL
     expiry) re-fetches.
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import adif_io
import pandas as pd

from .client import CloudlogClient

log = logging.getLogger(__name__)

_TEXT_UPPER_COLS = (
    "call",
    "band",
    "mode",
    "submode",
    "country",
    "gridsquare",
    "state",
    "cnty",
    "prop_mode",
    "sat_name",
    "lotw_qsl_rcvd",
    "qsl_rcvd",
    "eqsl_qsl_rcvd",
)


def parse_adif(adif: str) -> pd.DataFrame:
    """Parse an ADIF string into a normalised DataFrame.

    Returns an empty DataFrame for empty/whitespace input.
    """
    if not adif or not adif.strip():
        return pd.DataFrame()

    qsos, _header = adif_io.read_from_string(adif)
    if not qsos:
        return pd.DataFrame()

    rows = [{k.lower(): v for k, v in q.items()} for q in qsos]
    df = pd.DataFrame(rows)

    # Build qso_datetime (UTC) from qso_date + time_on.
    if "qso_date" in df.columns:
        time_on = df.get("time_on")
        if time_on is None:
            time_on = pd.Series(["000000"] * len(df))
        time_on = time_on.fillna("0000").astype(str).str.replace(r"\D", "", regex=True)
        # Pad to HHMMSS — Cloudlog usually emits HHMM.
        time_on = time_on.str.pad(width=6, side="right", fillchar="0").str.slice(0, 6)
        date = df["qso_date"].astype(str)
        df["qso_datetime"] = pd.to_datetime(
            date + time_on,
            format="%Y%m%d%H%M%S",
            errors="coerce",
            utc=True,
        )
    else:
        df["qso_datetime"] = pd.NaT

    # Uppercase + strip key text fields, leaving NaN intact.
    for col in _TEXT_UPPER_COLS:
        if col in df.columns:
            df[col] = df[col].where(df[col].isna(), df[col].astype(str).str.upper().str.strip())

    return df


class AdifCache:
    """Per-station-id TTL cache for parsed ADIF DataFrames."""

    def __init__(self, client: CloudlogClient, ttl_seconds: int):
        self._client = client
        self._ttl = ttl_seconds
        self._cache: dict[int, tuple[float, pd.DataFrame]] = {}

    async def get(self, station_id: int, *, force: bool = False) -> pd.DataFrame:
        now = time.monotonic()
        if not force and station_id in self._cache:
            fetched_at, df = self._cache[station_id]
            if now - fetched_at < self._ttl:
                return df

        log.info("fetching ADIF for station_id=%s", station_id)
        t0 = time.monotonic()
        adif = await self._client.get_contacts_adif(station_id)
        df = parse_adif(adif)
        elapsed = time.monotonic() - t0
        log.info(
            "ADIF station_id=%s parsed: %d QSOs in %.2fs",
            station_id,
            len(df),
            elapsed,
        )
        self._cache[station_id] = (time.monotonic(), df)
        return df

    def invalidate(self, station_id: Optional[int] = None) -> None:
        if station_id is None:
            self._cache.clear()
        else:
            self._cache.pop(station_id, None)

    def status(self) -> dict:
        now = time.monotonic()
        return {
            "ttl_seconds": self._ttl,
            "entries": [
                {
                    "station_id": sid,
                    "qsos": int(len(df)),
                    "age_seconds": int(now - fetched_at),
                }
                for sid, (fetched_at, df) in self._cache.items()
            ],
        }
