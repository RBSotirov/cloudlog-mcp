from __future__ import annotations

from cloudlog_mcp import stats


def test_summary(sample_df):
    out = stats.stats_summary(sample_df)
    assert out["total_qsos"] == 20
    assert out["unique_callsigns"] == 18
    assert out["unique_dxcc"] == 11
    assert out["unique_grids"] == 16
    assert out["date_range"]["from"].startswith("2025-01-15")
    assert out["date_range"]["to"].startswith("2025-04-10")


def test_summary_filtered_by_date(sample_df):
    # February only — see fixture: 7 entries land in 2025-02.
    out = stats.stats_summary(sample_df, since="2025-02-01", until="2025-02-28")
    assert out["total_qsos"] == 7


def test_by_band(sample_df):
    out = stats.stats_by_band(sample_df)["counts"]
    assert out == {"20M": 9, "40M": 5, "80M": 4, "15M": 2}


def test_by_mode_collapsed(sample_df):
    out = stats.stats_by_mode(sample_df, collapse_modes=True)["counts"]
    # SSB stays SSB (its submode is USB/LSB, but the mode field is already SSB).
    assert out == {"FT8": 9, "CW": 6, "SSB": 4, "FT4": 1}


def test_by_year(sample_df):
    out = stats.stats_by_year(sample_df)["counts"]
    assert out == {"2025": 20}


def test_by_month(sample_df):
    out = stats.stats_by_month(sample_df)["counts"]
    assert out == {
        "2025-01": 5,
        "2025-02": 7,
        "2025-03": 6,
        "2025-04": 2,
    }


def test_by_dxcc(sample_df):
    out = stats.stats_by_dxcc(sample_df)["counts"]
    assert out["UNITED STATES"] == 7
    assert out["JAPAN"] == 3
    assert out["ENGLAND"] == 2
    # Ten more singletons.
    singletons = [k for k, v in out.items() if v == 1]
    assert len(singletons) == 8


def test_by_band_mode_pivot(sample_df):
    out = stats.stats_by_band_mode(sample_df, collapse_modes=True)["pivot"]
    assert out["20M"]["FT8"] == 4
    assert out["20M"]["CW"] == 4
    assert out["20M"]["SSB"] == 1
    assert out["40M"]["FT8"] == 1
    assert out["40M"]["FT4"] == 1
    assert out["40M"]["CW"] == 1
    assert out["40M"]["SSB"] == 2
    assert out["80M"]["FT8"] == 3
    assert out["80M"]["SSB"] == 1
    assert out["15M"]["CW"] == 1
    assert out["15M"]["FT8"] == 1


def test_dxcc_summary_confirmation_counts(sample_df):
    out = stats.dxcc_summary(sample_df)["entities"]
    by_country = {row["country"]: row for row in out}
    usa = by_country["UNITED STATES"]
    assert usa["worked"] == 7
    # USA LoTW: K1ABC(15)Y, K2DEF N, K3GHI Y, K1ABC(03) Y, W1AW Y, K1ABC(20) Y, K9ABC N → 5
    assert usa["confirmed_lotw"] == 5
    # USA any-confirmed: K1ABC(15) Y/N → Y, K2DEF N/N → N, K3GHI Y/Y → Y,
    # K1ABC(03) Y/Y → Y, W1AW Y/Y → Y, K1ABC(20) Y/Y → Y, K9ABC N/N → N → 5
    assert usa["confirmed_any"] == 5

    bulgaria = by_country["BULGARIA"]
    assert bulgaria["confirmed_lotw"] == 0
    assert bulgaria["confirmed_any"] == 1  # paper QSL Y


def test_grid_summary_per_band(sample_df):
    out = stats.grid_summary(sample_df, per_band=True)
    assert out["unique_grids"] == 16
    # 20m grids: FN42, QF22, JO50, PM85, GG87, KO95, RF80, IO91 → 8 unique
    assert out["per_band"]["20M"] == 8


def test_recent_qsos_default_limit(sample_df):
    out = stats.recent_qsos(sample_df)
    assert out["count"] == 20  # fixture has only 20
    # Newest first: 2025-04-10 K9ABC.
    assert out["qsos"][0]["call"] == "K9ABC"


def test_search_qsos_by_callsign(sample_df):
    out = stats.search_qsos(sample_df, callsign="k1abc")
    assert out["count"] == 3
    assert all(q["call"] == "K1ABC" for q in out["qsos"])


def test_search_qsos_by_grid_prefix(sample_df):
    out = stats.search_qsos(sample_df, grid="PM")
    # JA1XYZ PM95, JA9XYZ PM85, JA1ABC PM95 → 3
    assert out["count"] == 3


def test_filter_by_band_and_mode(sample_df):
    out = stats.stats_summary(sample_df, band="20m", mode="FT8")
    # 20m FT8: K1ABC, VK3ABC, PY1ABC, ZL1ABC → 4
    assert out["total_qsos"] == 4
