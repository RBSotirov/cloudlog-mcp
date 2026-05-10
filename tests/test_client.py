from __future__ import annotations

from pathlib import Path

import httpx
import pytest
import respx

from cloudlog_mcp.client import (
    CloudlogAuthError,
    CloudlogClient,
    CloudlogConfigError,
    CloudlogError,
)


pytestmark = pytest.mark.asyncio

BASE = "https://cloudlog.test/index.php"
KEY = "cl_test_key_abcdef"
FIXTURE_ADIF = Path(__file__).parent / "fixtures" / "sample.adi"


async def _make(settings) -> CloudlogClient:
    return CloudlogClient(settings)


@respx.mock
async def test_auth_success(settings):
    respx.get(f"{BASE}/api/auth/{KEY}").mock(
        return_value=httpx.Response(200, json={"status": "valid", "rights": "rw"})
    )
    async with await _make(settings) as c:
        out = await c.auth()
    assert out["rights"] == "rw"


@respx.mock
async def test_auth_401_raises_auth_error(settings):
    respx.get(f"{BASE}/api/auth/{KEY}").mock(return_value=httpx.Response(401))
    async with await _make(settings) as c:
        with pytest.raises(CloudlogAuthError):
            await c.auth()


@respx.mock
async def test_html_response_raises_config_error(settings):
    respx.get(f"{BASE}/api/auth/{KEY}").mock(
        return_value=httpx.Response(
            200,
            text="<html><body>Login</body></html>",
            headers={"content-type": "text/html"},
        )
    )
    async with await _make(settings) as c:
        with pytest.raises(CloudlogConfigError):
            await c.auth()


@respx.mock
async def test_redacts_api_key_in_errors(settings):
    respx.get(f"{BASE}/api/auth/{KEY}").mock(
        return_value=httpx.Response(500, text=f"server failure for {KEY}")
    )
    async with await _make(settings) as c:
        with pytest.raises(CloudlogError) as ei:
            await c.auth()
    assert KEY not in str(ei.value)
    assert "cl_***" in str(ei.value)


@respx.mock
async def test_station_info(settings):
    respx.get(f"{BASE}/api/station_info/{KEY}").mock(
        return_value=httpx.Response(
            200,
            json=[
                {"station_id": "1", "station_callsign": "LZ3RBS", "station_active": "1"},
                {"station_id": "2", "station_callsign": "LZ3RBS/P", "station_active": "0"},
            ],
        )
    )
    async with await _make(settings) as c:
        stations = await c.station_info()
    assert len(stations) == 2
    assert stations[0]["station_callsign"] == "LZ3RBS"


@respx.mock
async def test_get_contacts_adif_text(settings):
    body = FIXTURE_ADIF.read_text(encoding="utf-8")
    respx.get(f"{BASE}/api/get_contacts_adif/{KEY}/1").mock(
        return_value=httpx.Response(200, text=body, headers={"content-type": "text/plain"})
    )
    async with await _make(settings) as c:
        adif = await c.get_contacts_adif(1)
    assert "<eor>" in adif


@respx.mock
async def test_get_contacts_adif_json_envelope(settings):
    respx.get(f"{BASE}/api/get_contacts_adif/{KEY}/1").mock(
        return_value=httpx.Response(200, json={"adif": "<call:5>K1ABC <eor>"})
    )
    async with await _make(settings) as c:
        adif = await c.get_contacts_adif(1)
    assert "K1ABC" in adif


@respx.mock
async def test_logbook_slugs_unwraps_envelope(settings):
    # Newer Cloudlog wraps the list in {"status": "success", "logbooks": [...]}
    respx.get(f"{BASE}/api/logbook_public_slugs_accessible/{KEY}").mock(
        return_value=httpx.Response(
            200,
            json={
                "status": "success",
                "count": 1,
                "logbooks": [
                    {"logbook_id": 1, "logbook_name": "LZ3RBS", "public_slug": "LZ3RBS"}
                ],
            },
        )
    )
    async with await _make(settings) as c:
        books = await c.logbook_public_slugs_accessible()
    assert len(books) == 1
    assert books[0]["public_slug"] == "LZ3RBS"


@respx.mock
async def test_logbook_slugs_handles_bare_list(settings):
    # Older Cloudlog returns a bare list.
    respx.get(f"{BASE}/api/logbook_public_slugs_accessible/{KEY}").mock(
        return_value=httpx.Response(200, json=[{"public_slug": "FOO"}])
    )
    async with await _make(settings) as c:
        books = await c.logbook_public_slugs_accessible()
    assert books[0]["public_slug"] == "FOO"


@respx.mock
async def test_probe_adif_export_true_on_text(settings):
    respx.get(f"{BASE}/api/get_contacts_adif/{KEY}/1").mock(
        return_value=httpx.Response(200, text="<eor>", headers={"content-type": "text/plain"})
    )
    async with await _make(settings) as c:
        assert await c.probe_adif_export(1) is True


@respx.mock
async def test_probe_adif_export_false_on_html_404(settings):
    respx.get(f"{BASE}/api/get_contacts_adif/{KEY}/1").mock(
        return_value=httpx.Response(
            404,
            text="<html>404</html>",
            headers={"content-type": "text/html"},
        )
    )
    async with await _make(settings) as c:
        assert await c.probe_adif_export(1) is False


@respx.mock
async def test_probe_adif_export_false_on_html_200(settings):
    # CodeIgniter occasionally serves the 404 page with a 200 status — guard
    # against that too.
    respx.get(f"{BASE}/api/get_contacts_adif/{KEY}/1").mock(
        return_value=httpx.Response(
            200,
            text="<html>404</html>",
            headers={"content-type": "text/html"},
        )
    )
    async with await _make(settings) as c:
        assert await c.probe_adif_export(1) is False


@respx.mock
async def test_check_callsign_posts_key_in_body(settings):
    route = respx.post(f"{BASE}/api/logbook_check_callsign").mock(
        return_value=httpx.Response(200, json={"result": "Worked"})
    )
    async with await _make(settings) as c:
        out = await c.check_callsign("K1ABC", "test-slug", band="20m")
    assert out["result"] == "Worked"
    sent = route.calls[0].request
    body = sent.read().decode()
    assert KEY in body  # key sent in body, not URL
    assert "K1ABC" in body
    assert "20m" in body
