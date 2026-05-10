"""Thin async wrapper over the Cloudlog REST API.

Cloudlog has two auth styles:
  * GET endpoints embed the key in the URL path: /api/<endpoint>/<key>[/...]
  * POST endpoints take the key in the JSON body alongside other fields.

The client centralises both styles, redacts the key from any user-visible
error string, and turns common failure modes (HTML login page, 401) into
typed exceptions.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

import httpx

from .config import Settings

log = logging.getLogger(__name__)


class CloudlogError(Exception):
    """Base class for all Cloudlog client errors."""


class CloudlogAuthError(CloudlogError):
    """Raised on 401 / invalid key responses."""


class CloudlogConfigError(CloudlogError):
    """Raised when the server returns HTML (typically a login redirect)."""


class CloudlogClient:
    def __init__(self, settings: Settings, client: Optional[httpx.AsyncClient] = None):
        self._settings = settings
        if client is None:
            self._client = httpx.AsyncClient(timeout=settings.http_timeout)
            self._owned = True
        else:
            self._client = client
            self._owned = False

    async def aclose(self) -> None:
        if self._owned:
            await self._client.aclose()

    async def __aenter__(self) -> "CloudlogClient":
        return self

    async def __aexit__(self, *_exc) -> None:
        await self.aclose()

    # -- URL helpers -------------------------------------------------------

    def _url(self, *parts: str) -> str:
        base = self._settings.base_url.rstrip("/")
        joined = "/".join(p.strip("/") for p in parts if p)
        return f"{base}/{joined}"

    def _redact(self, text: str) -> str:
        return text.replace(self._settings.api_key, "cl_***")

    # -- response handling -------------------------------------------------

    def _check_response(self, r: httpx.Response) -> None:
        ct = r.headers.get("content-type", "").lower()
        if "html" in ct:
            raise CloudlogConfigError(
                "Cloudlog returned HTML — base URL is wrong or session is required"
            )
        if r.status_code == 401:
            raise CloudlogAuthError("Cloudlog rejected API key (HTTP 401)")
        if r.status_code >= 400:
            body = self._redact(r.text[:200])
            raise CloudlogError(f"Cloudlog HTTP {r.status_code}: {body}")

    def _parse_json(self, r: httpx.Response) -> Any:
        try:
            return r.json()
        except ValueError:
            return r.text

    # -- GET endpoints (key in URL) ---------------------------------------

    async def auth(self) -> dict:
        url = self._url("api", "auth", self._settings.api_key)
        r = await self._client.get(url)
        self._check_response(r)
        data = self._parse_json(r)
        if isinstance(data, dict) and data.get("status") and data.get("status") != "valid":
            raise CloudlogAuthError(f"Cloudlog auth status={data.get('status')}")
        return data if isinstance(data, dict) else {"status": "valid", "rights": "r"}

    async def statistics(self) -> dict:
        url = self._url("api", "statistics", self._settings.api_key)
        r = await self._client.get(url)
        self._check_response(r)
        data = self._parse_json(r)
        return data if isinstance(data, dict) else {}

    async def station_info(self) -> list[dict]:
        url = self._url("api", "station_info", self._settings.api_key)
        r = await self._client.get(url)
        self._check_response(r)
        data = self._parse_json(r)
        return data if isinstance(data, list) else []

    @staticmethod
    def _unwrap_logbooks(data: Any) -> list[dict]:
        """Cloudlog wraps the slugs list as `{"status": ..., "logbooks": [...]}`
        on some versions and returns a bare list on others. Normalise both."""
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("logbooks"), list):
            return data["logbooks"]
        return []

    async def logbook_public_slugs(self) -> list[dict]:
        url = self._url("api", "logbook_public_slugs", self._settings.api_key)
        r = await self._client.get(url)
        self._check_response(r)
        return self._unwrap_logbooks(self._parse_json(r))

    async def logbook_public_slugs_accessible(self) -> list[dict]:
        url = self._url(
            "api", "logbook_public_slugs_accessible", self._settings.api_key
        )
        r = await self._client.get(url)
        self._check_response(r)
        return self._unwrap_logbooks(self._parse_json(r))

    async def probe_adif_export(self, station_id: int) -> bool:
        """Cheap check: does this Cloudlog expose `/api/get_contacts_adif`?

        Streams the response and looks only at status + content-type, so we
        don't pull the entire log just to find out it's a 404 page. Older
        Cloudlog installs (< v2.5) and some forks lack this endpoint and
        respond with the framework's HTML 404.
        """
        url = self._url(
            "api", "get_contacts_adif", self._settings.api_key, str(station_id)
        )
        req = self._client.build_request("GET", url)
        r = await self._client.send(req, stream=True)
        try:
            if r.status_code >= 400:
                return False
            ct = r.headers.get("content-type", "").lower()
            return "html" not in ct
        finally:
            await r.aclose()

    async def get_contacts_adif(self, station_id: int) -> str:
        """Return the full ADIF dump for a station profile.

        Cloudlog returns one of:
          * text/plain ADIF body
          * JSON envelope `{"adif": "..."}` (newer versions)
        Both are normalised to a plain ADIF string.
        """
        url = self._url(
            "api", "get_contacts_adif", self._settings.api_key, str(station_id)
        )
        r = await self._client.get(url)
        self._check_response(r)
        ct = r.headers.get("content-type", "").lower()
        if "json" in ct:
            data = self._parse_json(r)
            if isinstance(data, dict):
                return data.get("adif") or data.get("ADIF") or ""
            return ""
        return r.text

    # -- POST endpoints (key in body) -------------------------------------

    async def _post(self, endpoint: str, body: dict) -> Any:
        url = self._url("api", endpoint)
        payload = {"key": self._settings.api_key, **body}
        r = await self._client.post(url, json=payload)
        self._check_response(r)
        return self._parse_json(r)

    async def check_callsign(
        self, callsign: str, logbook_slug: str, band: Optional[str] = None
    ) -> dict:
        body: dict[str, Any] = {
            "logbook_public_slug": logbook_slug,
            "callsign": callsign,
        }
        if band:
            body["band"] = band
        data = await self._post("logbook_check_callsign", body)
        return data if isinstance(data, dict) else {"raw": data}

    async def check_grid(
        self, grid: str, logbook_slug: str, band: Optional[str] = None
    ) -> dict:
        body: dict[str, Any] = {
            "logbook_public_slug": logbook_slug,
            "grid": grid,
        }
        if band:
            body["band"] = band
        data = await self._post("logbook_check_grid", body)
        return data if isinstance(data, dict) else {"raw": data}

    async def check_country(
        self,
        callsign: str,
        logbook_slug: str,
        type_: Optional[str] = None,
        band: Optional[str] = None,
        mode: Optional[str] = None,
    ) -> dict:
        body: dict[str, Any] = {
            "logbook_public_slug": logbook_slug,
            "callsign": callsign,
        }
        if type_:
            body["type"] = type_
        if band:
            body["band"] = band
        if mode:
            body["mode"] = mode
        data = await self._post("logbook_check_country", body)
        return data if isinstance(data, dict) else {"raw": data}

    async def worked_status(
        self,
        callsign: str,
        logbook_slug: str,
        band: Optional[str] = None,
        mode: Optional[str] = None,
        gridsquare: Optional[str] = None,
    ) -> dict:
        body: dict[str, Any] = {
            "logbook_public_slug": logbook_slug,
            "callsign": callsign,
        }
        if band:
            body["band"] = band
        if mode:
            body["mode"] = mode
        if gridsquare:
            body["gridsquare"] = gridsquare
        data = await self._post("logbook_worked_status", body)
        return data if isinstance(data, dict) else {"raw": data}

    async def add_qso_adif(
        self, adif: str, station_profile_id: int, type_: str = "adif"
    ) -> dict:
        body = {
            "station_profile_id": station_profile_id,
            "type": type_,
            "string": adif,
        }
        data = await self._post("qso", body)
        return data if isinstance(data, dict) else {"raw": data}
