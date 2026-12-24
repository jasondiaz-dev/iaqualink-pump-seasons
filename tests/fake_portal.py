"""A small web server that imitates the iAquaLink portal in front of a FakeController."""

from __future__ import annotations

import asyncio

from aiohttp import web

from .fake_controller import FakeController

EMAIL, PASSWORD, SERIAL, LINK = "owner@example.com", "secret-pass", "SN-SECRET-1", "LINK-SECRET"


class FakePortal:
    def __init__(self, controller: FakeController) -> None:
        self.controller = controller
        self.system_type = 0
        self.logins = 0
        self.token = "TOKEN-SECRET-0"
        self.stream_headers: dict[str, str] = {}
        self.locations = [
            {"serial_number": SERIAL, "Name": "Pool", "device_type": "iaqua", "touchLink": LINK},
            {"serial_number": "X", "Name": "Robot", "device_type": "cyclonext", "touchLink": ""},
        ]
        self.streams = 0

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/login", self._login)
        app.router.add_get("/v2/userId", self._user)
        app.router.add_get("/v2/users/{id}/locations", self._locations)
        app.router.add_get("/v2/webtouch/init", self._init)
        app.router.add_get("/stream", self._stream)
        app.router.add_post("/v2/webtouch/command", self._command)
        return app

    def expire_token(self) -> None:
        self.token = "TOKEN-SECRET-expired-elsewhere"

    def _check(self, request: web.Request, expected: str) -> None:
        if request.headers.get("Authorization") != expected:
            raise web.HTTPUnauthorized

    async def _login(self, request: web.Request) -> web.Response:
        body = await request.json()
        if (body["email"], body["password"]) != (EMAIL, PASSWORD):
            raise web.HTTPUnauthorized
        self.logins += 1
        self.token = f"TOKEN-SECRET-{self.logins}"
        return web.json_response({"userPoolOAuth": {"IdToken": self.token}})

    async def _user(self, request: web.Request) -> web.Response:
        self._check(request, f"Bearer {self.token}")
        return web.json_response({"session_user_id": "42"})

    async def _locations(self, request: web.Request) -> web.Response:
        self._check(request, f"Bearer {self.token}")
        assert request.match_info["id"] == "42"
        return web.json_response({"locations": self.locations})

    async def _init(self, request: web.Request) -> web.Response:
        self._check(request, self.token)
        assert request.query["actionID"] == LINK
        return web.json_response(
            {
                "systemType": self.system_type,
                "serverConnection": str(request.url.origin()) + "/stream?key=STREAM-SECRET",
                "actionIdMasterStart": "start-id",
                "actionIdMasterId": "master-id",
                "actionIdMasterSTB": "stb-id",
            }
        )

    async def _stream(self, request: web.Request) -> web.StreamResponse:
        self.stream_headers = dict(request.headers)
        response = web.StreamResponse(headers={"Content-Type": "text/html"})
        await response.prepare(request)
        queue: asyncio.Queue[str | None] = asyncio.Queue()
        await self.controller.open(queue.put_nowait, lambda: queue.put_nowait(None))
        self.streams += 1
        try:
            while (chunk := await queue.get()) is not None:
                await response.write(chunk.encode())
        except ConnectionResetError:
            pass
        finally:
            self.streams -= 1
        return response

    async def _command(self, request: web.Request) -> web.Response:
        self._check(request, self.token)
        body = await request.json()
        kind = {"start-id": "start", "master-id": "id", "stb-id": "stb"}[body["actionID"]]
        assert isinstance(body["command"], str) and body["dt"]
        await self.controller.send(kind, int(body["command"]), body.get("text"))
        return web.Response(text="")
