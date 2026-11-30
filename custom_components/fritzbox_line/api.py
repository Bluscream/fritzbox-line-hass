"""Async client for the FRITZ!Box web UI: login, data.lua pages and the FRITZ!OS 8 REST API.

Everything here is what the box's own web interface uses; TR-064 (used by HA's core ``fritz``
integration) does not expose DOCSIS/DSL line details, backup-connection state or traffic history.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from typing import cast

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

# The web UI can take tens of seconds per request while the box is busy (FRITZ!OS docs and
# field experience); keep a generous bound but never wait forever.
_TIMEOUT = aiohttp.ClientTimeout(total=90)
_SID_PATTERN = re.compile(r"<SID>([0-9a-f]{16})</SID>")
_CHALLENGE_PATTERN = re.compile(r"<Challenge>([^<]+)</Challenge>")
_BLOCK_PATTERN = re.compile(r"<BlockTime>(\d+)</BlockTime>")
_BOXINFO_PATTERN = re.compile(r"<j:(Name|Version|Serial|HW|OEM)>([^<]*)</j:\1>")
_INVALID_SID = "0000000000000000"

type JsonObject = dict[str, object]


class FritzError(Exception):
    """Base error for this client."""


class FritzConnectionError(FritzError):
    """The box could not be reached or answered with something unusable."""


class FritzAuthError(FritzError):
    """The box rejected the credentials."""


def pbkdf2_response(challenge: str, password: str) -> str:
    """Answer a ``2$iter1$salt1$iter2$salt2`` login challenge (FRITZ!OS 7.24+)."""
    try:
        version, iter1, salt1, iter2, salt2 = challenge.split("$")
    except ValueError as err:
        raise FritzAuthError("Unsupported login challenge format") from err
    if version != "2":
        raise FritzAuthError("Box offered only the legacy MD5 login; FRITZ!OS 7.24+ is required")
    hash1 = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt1), int(iter1))
    hash2 = hashlib.pbkdf2_hmac("sha256", hash1, bytes.fromhex(salt2), int(iter2))
    return f"{salt2}${hash2.hex()}"


class FritzWebClient:
    """One logged-in web session, re-established transparently when it expires."""

    def __init__(
        self, session: aiohttp.ClientSession, host: str, username: str, password: str
    ) -> None:
        self._session = session
        self._base = URL(host)
        self._username = username
        self._password = password
        self._sid: str | None = None
        # The box serialises web requests anyway; one at a time avoids session churn.
        self._lock = asyncio.Lock()

    async def async_login(self) -> None:
        """Run the PBKDF2 challenge/response login and keep the session id."""
        login_url = (self._base / "login_sid.lua").with_query(version="2")
        text = await self._async_text("GET", login_url)
        match = _CHALLENGE_PATTERN.search(text)
        if match is None:
            raise FritzConnectionError("Login page did not contain a challenge")
        blocked = _BLOCK_PATTERN.search(text)
        if blocked and int(blocked[1]) > 0:
            raise FritzAuthError(f"Box blocks logins for {blocked[1]} more seconds")
        response = await asyncio.get_running_loop().run_in_executor(
            None, pbkdf2_response, match[1], self._password
        )
        reply = await self._async_text(
            "POST", login_url, data={"username": self._username, "response": response}
        )
        sid = _SID_PATTERN.search(reply)
        if sid is None or sid[1] == _INVALID_SID:
            raise FritzAuthError("FRITZ!Box rejected the username or password")
        self._sid = sid[1]

    async def async_box_info(self) -> dict[str, str]:
        """Public ``jason_boxinfo.xml``: model name, firmware, serial (no login needed)."""
        xml = await self._async_text("GET", self._base / "jason_boxinfo.xml")
        info = {
            tag.lower(): value.strip()
            for tag, value in _BOXINFO_PATTERN.findall(xml)
            if value.strip()
        }
        if "name" not in info:
            raise FritzConnectionError("Device did not identify as a FRITZ!Box")
        return info

    async def async_logout(self) -> None:
        """End the session so reloads don't exhaust the box's session slots."""
        if self._sid is None:
            return
        sid, self._sid = self._sid, None
        try:
            await self._async_text(
                "POST",
                (self._base / "login_sid.lua").with_query(version="2"),
                data={"logout": "1", "sid": sid},
            )
        except FritzError as err:
            _LOGGER.debug("Logout failed (%s); the session expires on its own", err)

    async def async_page(self, page: str) -> JsonObject:
        """Fetch one ``data.lua`` page's ``data`` object (e.g. ``docInfo``, ``dslStat``)."""
        body = await self._async_with_session(lambda: self._fetch_page(page))
        if body.get("pid") != page:
            # Unknown pages fall back to the overview: the feature isn't on this box/line.
            raise FritzPageUnavailableError(page)
        data = body.get("data")
        if not isinstance(data, dict):
            raise FritzConnectionError(f"Page {page} returned no data object")
        return cast(JsonObject, data)

    async def async_page_html(self, page: str) -> str:
        """Fetch a legacy ``data.lua`` page that renders HTML instead of JSON (e.g. ``dvbTun``).

        Such pages embed the session id; its absence means we got the login page instead.
        """

        async def fetch() -> str:
            sid = self._sid or ""
            html = await self._async_text(
                "POST", self._base / "data.lua", data={"sid": sid, "xhr": "1", "page": page}
            )
            if sid not in html:
                raise _SessionExpiredError
            return html

        return await self._async_with_session(fetch)

    async def async_rest(self, path: str, **query: str) -> JsonObject:
        """Call ``/api/v0/<path>`` (FRITZ!OS 8 REST API used by the new web UI)."""
        return await self._async_with_session(lambda: self._fetch_rest(path, query))

    async def _async_with_session[R](self, fetch: Callable[[], Awaitable[R]]) -> R:
        async with self._lock:
            if self._sid is None:
                await self.async_login()
            try:
                return await fetch()
            except _SessionExpiredError:
                await self.async_login()
                return await fetch()

    async def _fetch_page(self, page: str) -> JsonObject:
        text = await self._async_text(
            "POST",
            self._base / "data.lua",
            data={"sid": self._sid or "", "xhr": "1", "page": page, "lang": "en"},
        )
        if text.lstrip().startswith("<"):
            # An HTML login page instead of JSON means the session expired.
            raise _SessionExpiredError
        return _decode(text, page)

    async def _fetch_rest(self, path: str, query: dict[str, str]) -> JsonObject:
        url = (self._base / "api" / "v0").joinpath(*path.split("/")).with_query(query)
        try:
            async with self._session.get(
                url, headers={"Authorization": f"AVM-SID {self._sid}"}, timeout=_TIMEOUT
            ) as response:
                if response.status in (401, 403):
                    raise _SessionExpiredError
                if response.status == 400:
                    raise FritzPageUnavailableError(path)
                response.raise_for_status()
                text = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise FritzConnectionError(f"REST request {path} failed") from err
        return _decode(text, path)

    async def _async_text(
        self, method: str, url: URL, *, data: dict[str, str] | None = None
    ) -> str:
        try:
            async with self._session.request(method, url, data=data, timeout=_TIMEOUT) as response:
                response.raise_for_status()
                return await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise FritzConnectionError(f"Request to {url.path} failed") from err


class FritzPageUnavailableError(FritzError):
    """The box does not offer this page/module (other line type or firmware)."""


class _SessionExpiredError(Exception):
    """Internal signal to log in again and retry once."""


def _decode(text: str, what: str) -> JsonObject:
    try:
        body = json.loads(text)
    except json.JSONDecodeError as err:
        raise FritzConnectionError(f"{what} did not return JSON") from err
    if not isinstance(body, dict):
        raise FritzConnectionError(f"{what} returned unexpected JSON")
    return cast(JsonObject, body)
