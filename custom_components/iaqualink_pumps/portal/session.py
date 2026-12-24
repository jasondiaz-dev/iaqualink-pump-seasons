"""Guarded button presses: every press names the screen it needs and the one it expects next."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Protocol

from .errors import StepError
from .screen import Screen

type Condition = Callable[[Screen], object]

HOME, MENU, STATUS = 1, 2, 6
QUIET = 0.6  # how long a screen must be still to count as complete
_NAVIGATION = (HOME, MENU, STATUS)
_NUMBER_SCREEN, _SPEED_LIST = 70, 47
_FORBIDDEN = {(45, 42)}  # "Restore Speed Defaults"


class Transport(Protocol):
    async def open(self, on_chunk: Callable[[str], None], on_end: Callable[[], None]) -> None: ...
    async def send(self, kind: str, command: int, text: str | None = None) -> None: ...
    async def close(self) -> None: ...


class Session:
    """One connection to the controller's screens."""

    def __init__(self, transport: Transport, timeout: float = 25.0) -> None:
        self.screen = Screen()
        self._transport = transport
        self._timeout = timeout
        self._ended = False
        self.quiet = QUIET
        self._wake = asyncio.Event()
        self.screen.on_change = self._wake.set

    async def open(self) -> None:
        await self._transport.open(self.screen.feed, self._end)
        await self._transport.send("start", HOME)
        await self._wait(None, 1, lambda s: s.button(0))

    async def close(self) -> None:
        await self._transport.close()

    async def goto(self, command: int, expect: int, until: Condition | None = None) -> None:
        """Press Home, Menu or Status, which work from every screen."""
        if command not in _NAVIGATION:
            raise ValueError(f"{command} is not a navigation button")
        await self._send_and_wait("id", command, None, None, expect, until, fresh=True)

    async def press(
        self, command: int, *, on: int, expect: int, until: Condition | None = None
    ) -> None:
        self._require(on)
        if (on, command) in _FORBIDDEN:
            raise StepError("That button is forbidden", self.screen.id)
        await self._send_and_wait("id", command, None, on, expect, until, fresh=on != expect)

    async def enter_number(self, value: int, until: Condition | None = None) -> None:
        self._require(_NUMBER_SCREEN)
        await self._send_and_wait(
            "stb", 128, str(value), _NUMBER_SCREEN, _SPEED_LIST, until, fresh=True
        )

    async def settle(self, quiet: float = 0.6) -> None:
        """Wait until the screen has stopped filling in, or for the usual timeout."""
        seen = -1
        for _ in range(20):
            if seen == self.screen.changes:
                break
            seen = self.screen.changes
            await asyncio.sleep(quiet)
        self._check_connected()

    def _end(self) -> None:
        self._ended = True
        self._wake.set()

    def _check_connected(self) -> None:
        if self._ended:
            raise StepError("The connection to the controller was lost", self.screen.id)

    def _require(self, screen_id: int) -> None:
        self._check_connected()
        if self.screen.id != screen_id:
            raise StepError(
                f"The controller is on screen {self.screen.id}, not {screen_id}. "
                "Someone else may be using it",
                self.screen.id,
            )

    async def _send_and_wait(
        self,
        kind: str,
        command: int,
        text: str | None,
        on: int | None,
        expect: int,
        until: Condition | None,
        *,
        fresh: bool,
    ) -> None:
        self._check_connected()
        renders = self.screen.renders
        await self._transport.send(kind, command, text)
        await self._wait(on, expect, until, renders if fresh else -1)

    async def _wait(
        self, on: int | None, expect: int, until: Condition | None, after_render: int = -1
    ) -> None:
        screen = self.screen
        try:
            async with asyncio.timeout(self._timeout):
                while True:
                    self._wake.clear()
                    self._check_connected()
                    fresh = screen.renders > after_render
                    if fresh and screen.id == expect and (until is None or until(screen)):
                        return
                    if on is not None and screen.id not in (on, expect):
                        raise StepError(
                            f"The controller went to screen {screen.id} instead of {expect}",
                            screen.id,
                        )
                    await self._wake.wait()
        except TimeoutError:
            raise StepError(
                f"The controller did not answer (screen {screen.id}, waiting for {expect})",
                screen.id,
            ) from None
