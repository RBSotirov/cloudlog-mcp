from __future__ import annotations

from pathlib import Path

import pytest

from cloudlog_mcp.adif import parse_adif
from cloudlog_mcp.config import Settings


FIXTURE = Path(__file__).parent / "fixtures" / "sample.adi"


@pytest.fixture
def sample_adif() -> str:
    return FIXTURE.read_text(encoding="utf-8")


@pytest.fixture
def sample_df(sample_adif):
    return parse_adif(sample_adif)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        base_url="https://cloudlog.test/index.php",
        api_key="cl_test_key_abcdef",
        default_station_id=1,
        default_logbook_slug="test-slug",
        cache_ttl_seconds=300,
        http_timeout=10,
    )
