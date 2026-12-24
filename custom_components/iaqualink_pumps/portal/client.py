"""Signing in to iAquaLink and opening a live session with a controller."""

from __future__ import annotations

import asyncio
import codecs
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from .errors import AuthError, PortalError, UnsupportedError
from .session import Session

LOGIN_URL = "https://prod.zodiac-io.com/users/v1/login"
API_URL = "https://prm.iaqualink.net/v2"
# The public key the iAquaLink app itself ships with; it identifies the app, not a user.
_APP_KEY = "EOOEMOW4YR6QNB07"
_TOUCH = {"Origin": "https://webtouch.iaqualink.net", "Referer": "https://webtouch.iaqualink.net/"}
_TIMEOUT = aiohttp.ClientTimeout(total=30)
_AQUALINK_RS = 0


@dataclass(frozen=True)
class Pool:
    serial: str = field(repr=False)
    name: str
    touch_link: str = field(repr=False)


class _Expired(Exception):
    """The sign-in token is no longer accepted."""


class PortalClient:
    """Keeps one signed-in account. Nothing it raises or logs contains account details."""

    def __init__(self, web: aiohttp.ClientSession, email: str, password: str) -> None:
        self._web = web
        self._email = email
        self._password = password
        self._token: str | None = None

    async def pools(self) -> list[Pool]:
        return await self._signed_in(self._pools)

    @asynccontextmanager
    async def session(self, serial: str) -> AsyncIterator[Session]:
        """Open the controller's screens; always closed again on the way out."""
        init = await self._signed_in(lambda: self._init(serial))
        session = Session(_HttpTransport(self._web, self._token or "", init))
        try:
            await session.open()
            yield session
        finally:
            await session.close()

    async def _signed_in[T](self, call: Callable[[], Awaitable[T]]) -> T:
        if self._token is None:
            await self._login()
        try:
            return await call()
        except _Expired:
            await self._login()
        try:
            return await call()
        except _Expired:
            raise AuthError("iAquaLink refused the sign-in") from None

    async def _login(self) -> None:
        body = {"api_key": _APP_KEY, "email": self._email, "password": self._password}
        try:
            data = await self._request("POST", LOGIN_URL, json=body)
            self._token = data["userPoolOAuth"]["IdToken"]
        except _Expired:
            raise AuthError("iAquaLink refused the email or password") from None
        except KeyError, TypeError:
            raise PortalError("iAquaLink sent an unexpected sign-in answer") from None

    async def _pools(self) -> list[Pool]:
        headers = {"Authorization": f"Bearer {self._token}"}
        try:
            user = (await self._request("GET", f"{API_URL}/userId", headers=headers))[
                "session_user_id"
            ]
            data = await self._request("GET", f"{API_URL}/users/{user}/locations", headers=headers)
            return [
                Pool(str(x["serial_number"]), x.get("Name") or "Pool", x["touchLink"])
                for x in data["locations"]
                if x.get("device_type") == "iaqua" and x.get("touchLink")
            ]
        except KeyError, TypeError:
            raise PortalError("iAquaLink sent an unexpected list of pools") from None

    async def _init(self, serial: str) -> dict[str, Any]:
        pool = next((p for p in await self._pools() if p.serial == serial), None)
        if pool is None:
            raise PortalError("This pool is no longer on the iAquaLink account")
        data = await self._request(
            "GET",
            f"{API_URL}/webtouch/init",
            params={"actionID": pool.touch_link},
            headers={"Authorization": self._token, **_TOUCH},
        )
        if data.get("systemType") != _AQUALINK_RS:
            raise UnsupportedError("Only AquaLink RS systems are supported")
        needed = (
            "serverConnection",
            "actionIdMasterStart",
            "actionIdMasterId",
            "actionIdMasterSTB",
        )
        if not all(data.get(key) for key in needed):
            raise PortalError("The controller is offline")
        return data

    async def _request(self, method: str, url: str, **kwargs: Any) -> Any:
        try:
            async with self._web.request(method, url, timeout=_TIMEOUT, **kwargs) as response:
                if response.status in (401, 403):
                    raise _Expired
                if response.status != 200:
                    raise PortalError(f"iAquaLink answered with error {response.status}")
                return await response.json(content_type=None)
        except aiohttp.ClientError, TimeoutError, ValueError:
            # aiohttp's own messages can contain the address, and with it the keys
            raise PortalError("iAquaLink could not be reached") from None


class _HttpTransport:
    """Carries button presses out and screen updates back."""

    def __init__(self, web: aiohttp.ClientSession, token: str, init: dict[str, Any]) -> None:
        self._web = web
        self._headers = {"Authorization": token, **_TOUCH}
        self._stream_url = init["serverConnection"]
        self._ids = {
            "start": init["actionIdMasterStart"],
            "id": init["actionIdMasterId"],
            "stb": init["actionIdMasterSTB"],
        }
        self._reader: asyncio.Task[None] | None = None

    async def open(self, on_chunk: Callable[[str], None], on_end: Callable[[], None]) -> None:
        try:
            response = await self._web.get(
                self._stream_url,
                # uncompressed, or updates are held back for about 11 seconds
                headers={**self._headers, "Accept-Encoding": "identity"},
                timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=120),
            )
        except aiohttp.ClientError, TimeoutError:
            raise PortalError("The controller's screen could not be opened") from None
        if response.status != 200:
            response.close()
            raise PortalError("The controller's screen could not be opened")
        self._reader = asyncio.create_task(self._read(response, on_chunk, on_end))

    async def _read(self, response, on_chunk, on_end) -> None:
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            async for chunk in response.content.iter_any():
                on_chunk(decoder.decode(chunk))
        except aiohttp.ClientError, TimeoutError:
            pass
        finally:
            response.close()
            on_end()

    async def send(self, kind: str, command: int, text: str | None = None) -> None:
        body = {
            "actionID": self._ids[kind],
            "command": str(command),
            "dt": str(int(time.time() * 1000)),
        }
        if text is not None:
            body["text"] = text
        try:
            async with self._web.post(
                f"{API_URL}/webtouch/command", json=body, headers=self._headers, timeout=_TIMEOUT
            ) as response:
                if response.status != 200:
                    raise PortalError(f"The controller refused a button ({response.status})")
        except aiohttp.ClientError, TimeoutError:
            raise PortalError("The connection to the controller was lost") from None

    async def close(self) -> None:
        if self._reader:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
