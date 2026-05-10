from __future__ import annotations

import pandas as pd

from cloudlog_mcp.adif import parse_adif


def test_parse_empty_returns_empty_dataframe():
    assert parse_adif("").empty
    assert parse_adif("   \n  ").empty


def test_parse_fixture_row_count(sample_df):
    assert len(sample_df) == 20


def test_columns_are_lowercase(sample_df):
    for col in sample_df.columns:
        assert col == col.lower(), f"non-lowercase column: {col}"


def test_qso_datetime_is_utc(sample_df):
    assert "qso_datetime" in sample_df.columns
    assert pd.api.types.is_datetime64_any_dtype(sample_df["qso_datetime"])
    # All rows have a parseable datetime in the fixture.
    assert sample_df["qso_datetime"].notna().all()
    assert str(sample_df["qso_datetime"].dt.tz) == "UTC"


def test_text_columns_normalised(sample_df):
    # Calls and bands should be uppercased.
    assert (sample_df["call"] == sample_df["call"].str.upper()).all()
    assert (sample_df["band"] == sample_df["band"].str.upper()).all()


def test_unique_callsigns(sample_df):
    assert sample_df["call"].nunique() == 18  # K1ABC appears 3 times


def test_distinct_dxccs(sample_df):
    assert sample_df["country"].nunique() == 11
