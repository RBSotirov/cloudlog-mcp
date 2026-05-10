"""Pure aggregation functions over a parsed ADIF DataFrame.

All functions accept the cached DataFrame and the same shared filter kwargs
(`since`, `until`, `band`, `mode`). Returning serialisable dicts keeps the
MCP layer trivial — just `return stats_summary(df, **filters)`.
"""
from __future__ import annotations

from typing import Any, Optional

import pandas as pd

# Submodes that should collapse to "SSB" when collapse_modes=True.
_MODE_COLLAPSE = {"USB": "SSB", "LSB": "SSB"}


def _filter(
    df: pd.DataFrame,
    since: Optional[str] = None,
    until: Optional[str] = None,
    band: Optional[str] = None,
    mode: Optional[str] = None,
) -> pd.DataFrame:
    if df.empty:
        return df
    out = df
    if since:
        s = pd.to_datetime(since, utc=True, errors="coerce")
        if pd.notna(s):
            out = out[out["qso_datetime"] >= s]
    if until:
        u = pd.to_datetime(until, utc=True, errors="coerce")
        if pd.notna(u):
            out = out[out["qso_datetime"] <= u]
    if band and "band" in out.columns:
        out = out[out["band"].astype(str).str.upper() == band.upper()]
    if mode and "mode" in out.columns:
        out = out[out["mode"].astype(str).str.upper() == mode.upper()]
    return out


def _collapse_mode_series(s: pd.Series) -> pd.Series:
    return s.astype(str).str.upper().map(lambda v: _MODE_COLLAPSE.get(v, v))


def _grid4(df: pd.DataFrame) -> pd.Series:
    if "gridsquare" not in df.columns:
        return pd.Series(dtype=str)
    g = df["gridsquare"].dropna().astype(str).str.upper().str.slice(0, 4)
    return g[g.str.len() == 4]


def _row_value(row: pd.Series, key: str) -> Any:
    if key not in row:
        return None
    v = row.get(key)
    if pd.isna(v):
        return None
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    return v


def stats_summary(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty:
        return {
            "total_qsos": 0,
            "unique_callsigns": 0,
            "unique_dxcc": 0,
            "unique_grids": 0,
            "date_range": None,
        }
    dt = df["qso_datetime"].dropna() if "qso_datetime" in df.columns else pd.Series([], dtype="datetime64[ns, UTC]")
    return {
        "total_qsos": int(len(df)),
        "unique_callsigns": int(df["call"].nunique()) if "call" in df.columns else 0,
        "unique_dxcc": int(df["dxcc"].nunique()) if "dxcc" in df.columns else 0,
        "unique_grids": int(_grid4(df).nunique()),
        "date_range": (
            {"from": dt.min().isoformat(), "to": dt.max().isoformat()} if not dt.empty else None
        ),
    }


def stats_by_band(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "band" not in df.columns:
        return {"counts": {}}
    counts = df["band"].value_counts()
    return {"counts": {str(k): int(v) for k, v in counts.items()}}


def stats_by_mode(df: pd.DataFrame, collapse_modes: bool = True, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "mode" not in df.columns:
        return {"counts": {}}
    s = df["mode"].copy()
    if collapse_modes:
        s = _collapse_mode_series(s)
    counts = s.value_counts()
    return {"counts": {str(k): int(v) for k, v in counts.items()}, "collapse_modes": collapse_modes}


def stats_by_year(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "qso_datetime" not in df.columns:
        return {"counts": {}}
    years = df["qso_datetime"].dropna().dt.year
    counts = years.value_counts().sort_index()
    return {"counts": {str(int(k)): int(v) for k, v in counts.items()}}


def stats_by_month(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "qso_datetime" not in df.columns:
        return {"counts": {}}
    keys = df["qso_datetime"].dropna().dt.strftime("%Y-%m")
    counts = keys.value_counts().sort_index()
    return {"counts": {k: int(v) for k, v in counts.items()}}


def stats_by_dxcc(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "country" not in df.columns:
        return {"counts": {}}
    counts = df.groupby("country").size().sort_values(ascending=False)
    return {"counts": {str(k): int(v) for k, v in counts.items()}}


def stats_by_band_mode(df: pd.DataFrame, collapse_modes: bool = True, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "band" not in df.columns or "mode" not in df.columns:
        return {"pivot": {}}
    work = df.copy()
    if collapse_modes:
        work["mode"] = _collapse_mode_series(work["mode"])
    pivot = pd.crosstab(work["band"], work["mode"])
    return {
        "pivot": {
            str(b): {str(m): int(v) for m, v in row.items() if v}
            for b, row in pivot.iterrows()
        },
        "collapse_modes": collapse_modes,
    }


def _confirmed_flags(g: pd.DataFrame) -> tuple[int, int]:
    """Return (confirmed_lotw, confirmed_any) counts for a slice."""
    lotw = 0
    if "lotw_qsl_rcvd" in g.columns:
        lotw = int((g["lotw_qsl_rcvd"].astype(str).str.upper() == "Y").sum())
    cols = [c for c in ("lotw_qsl_rcvd", "qsl_rcvd", "eqsl_qsl_rcvd") if c in g.columns]
    if not cols:
        return lotw, 0
    flags = pd.concat([g[c].astype(str).str.upper() == "Y" for c in cols], axis=1).any(axis=1)
    return lotw, int(flags.sum())


def dxcc_summary(df: pd.DataFrame, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "country" not in df.columns:
        return {"entities": []}
    rows = []
    for country, g in df.groupby("country"):
        lotw, any_conf = _confirmed_flags(g)
        rows.append(
            {
                "country": str(country),
                "worked": int(len(g)),
                "confirmed_lotw": lotw,
                "confirmed_any": any_conf,
            }
        )
    rows.sort(key=lambda r: -r["worked"])
    return {"entities": rows}


def grid_summary(df: pd.DataFrame, per_band: bool = False, **filters) -> dict:
    df = _filter(df, **filters)
    if df.empty or "gridsquare" not in df.columns:
        return {"unique_grids": 0}
    g4 = _grid4(df)
    out: dict[str, Any] = {"unique_grids": int(g4.nunique())}
    if per_band and "band" in df.columns:
        work = df.assign(_g4=df["gridsquare"].astype(str).str.upper().str.slice(0, 4))
        work = work[work["_g4"].str.len() == 4]
        per = work.groupby("band")["_g4"].nunique().sort_values(ascending=False)
        out["per_band"] = {str(k): int(v) for k, v in per.items()}
    return out


_QSO_DETAIL_COLS = (
    "call",
    "qso_datetime",
    "band",
    "mode",
    "submode",
    "freq",
    "gridsquare",
    "country",
    "dxcc",
    "lotw_qsl_rcvd",
    "qsl_rcvd",
)


def _row_to_qso(row: pd.Series, df_cols: set[str]) -> dict:
    return {k: _row_value(row, k) for k in _QSO_DETAIL_COLS if k in df_cols}


def recent_qsos(df: pd.DataFrame, limit: int = 20, **filters) -> dict:
    df = _filter(df, **filters)
    limit = max(1, min(int(limit), 500))
    if df.empty:
        return {"qsos": [], "count": 0, "truncated": False}
    out = df.sort_values("qso_datetime", ascending=False).head(limit)
    cols = set(df.columns)
    qsos = [_row_to_qso(row, cols) for _, row in out.iterrows()]
    return {"qsos": qsos, "count": len(qsos), "truncated": False}


def search_qsos(
    df: pd.DataFrame,
    callsign: Optional[str] = None,
    dxcc: Optional[str] = None,
    grid: Optional[str] = None,
    limit: int = 100,
    **filters,
) -> dict:
    df = _filter(df, **filters)
    if df.empty:
        return {"qsos": [], "count": 0, "truncated": False}
    out = df
    if callsign and "call" in out.columns:
        out = out[out["call"].astype(str).str.upper() == callsign.upper()]
    if dxcc and "country" in out.columns:
        out = out[out["country"].astype(str).str.upper().str.contains(dxcc.upper(), na=False)]
    if grid and "gridsquare" in out.columns:
        out = out[out["gridsquare"].astype(str).str.upper().str.startswith(grid.upper())]

    limit = max(1, min(int(limit), 500))
    truncated = len(out) > limit
    out = out.sort_values("qso_datetime", ascending=False).head(limit)
    cols = set(df.columns)
    qsos = [_row_to_qso(row, cols) for _, row in out.iterrows()]
    return {
        "qsos": qsos,
        "count": len(qsos),
        "truncated": truncated,
        "hint": "result list capped at 500" if truncated else None,
    }
