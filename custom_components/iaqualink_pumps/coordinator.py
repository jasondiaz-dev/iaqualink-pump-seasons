"""Polling, the season switch, and what is remembered between restarts."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_PUMPS,
    CONF_SEASON,
    CONF_SERIAL,
    CONF_SPEEDS,
    DOMAIN,
    POLL_INTERVAL,
    SEASONS,
    SPEED_KINDS,
    UNFINISHED,
)
from .portal.client import PortalClient
from .portal.errors import AuthError, PortalError, SeasonError
from .portal.pumps import PumpRef, Speeds, Status, apply_speeds, read_speeds, read_status

_LOGGER = logging.getLogger(__name__)

type PumpSeasonsConfigEntry = ConfigEntry[PumpSeasonsCoordinator]


class PumpSeasonsCoordinator(DataUpdateCoordinator[Status]):
    config_entry: PumpSeasonsConfigEntry

    def __init__(self, hass: HomeAssistant, entry: PumpSeasonsConfigEntry) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=POLL_INTERVAL
        )
        self.pumps = [PumpRef(**p) for p in entry.data[CONF_PUMPS]]
        self.job: str | None = None  # what a switch or check is doing right now
        self.job_task: asyncio.Task[None] | None = None
        self._client = PortalClient(
            async_create_clientsession(hass), entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD]
        )
        self._lock = asyncio.Lock()  # one session with the controller at a time
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self.saved: dict[str, Any] = {}

    async def async_load(self) -> None:
        data = self.config_entry.data
        self.saved = await self._store.async_load() or {
            "season": data[CONF_SEASON],
            "since": dt_util.utcnow().isoformat(),
            "unfinished": False,
            "target": None,  # the season an unfinished switch was for
            "left_off": [],  # pumps a switch turned off and has not seen running again
            "differences": [],
            "speeds": {s: {n: dict(v) for n, v in data[CONF_SPEEDS].items()} for s in SEASONS},
        }
        await self._store.async_save(self.saved)
        if self.saved["left_off"]:
            off = " and ".join(self.saved["left_off"])
            self._notify(f"The switch to {self.saved['target']} was interrupted. {off} may be off.")

    # ---------- what the entities show ----------

    @property
    def season(self) -> str:
        return UNFINISHED if self.saved["unfinished"] else self.saved["season"]

    def speeds(self, season: str) -> dict[int, Speeds]:
        return {int(n): Speeds(**v) for n, v in self.saved["speeds"][season].items()}

    async def async_set_speed(self, season: str, pump: int, kind: str, value: int) -> None:
        """Remember a speed. The controller only hears about it on the next switch."""
        self.saved["speeds"][season][str(pump)][kind] = value
        await self._save()

    async def _save(self) -> None:
        await self._store.async_save(self.saved)
        self.async_update_listeners()

    # ---------- polling ----------

    async def _async_update_data(self) -> Status:
        if self._lock.locked():
            return self.data or Status()
        async with self._lock:
            try:
                async with self._client.session(self.config_entry.data[CONF_SERIAL]) as session:
                    status = await read_status(session)
            except AuthError as err:
                raise ConfigEntryAuthFailed(str(err)) from None
            except PortalError as err:
                raise UpdateFailed(str(err)) from None
        running = {n for n, pump in status.pumps.items() if not pump.offline}
        waiting = self.saved["left_off"]
        left_off = [p.name for p in self.pumps if p.name in waiting and p.number not in running]
        if left_off != waiting:
            self.saved["left_off"] = left_off
            await self._store.async_save(self.saved)
        return status

    # ---------- switch and check ----------

    def start_switch(self, season: str) -> None:
        self._start(lambda: self._switch(season))

    def start_check(self) -> None:
        self._start(self._check)

    def _start(self, job: Callable[[], Awaitable[None]]) -> None:
        if self.job_task and not self.job_task.done():
            raise HomeAssistantError("A season switch or speed check is already running")
        self.job = "Connecting"
        self.job_task = self.config_entry.async_create_background_task(
            self.hass, self._run(job), f"{DOMAIN} job"
        )
        self.async_update_listeners()

    async def _run(self, job: Callable[[], Awaitable[None]]) -> None:
        try:
            async with self._lock:
                await job()
        except AuthError as err:
            self._notify(f"{err}. Sign in again under Settings, Devices & services.")
            self.config_entry.async_start_reauth(self.hass)
        except PortalError as err:
            self._notify(f"{err}.")
        except Exception:
            _LOGGER.exception("A season switch or speed check failed")
            self._notify("Something unexpected went wrong. The Home Assistant log has the details.")
        finally:
            self.job = None
            self.async_update_listeners()
        await self.async_request_refresh()

    def _progress(self, text: str) -> None:
        self.job = text
        self.async_update_listeners()

    async def _switch(self, season: str) -> None:
        target = self.speeds(season)

        was_unfinished = self.saved["unfinished"]

        async def on_change(left_off: list[str]) -> None:
            # Written to disk before each press, so a restart partway can be explained.
            self.saved.update(unfinished=True, target=season, left_off=left_off)
            await self._save()

        try:
            async with self._client.session(self.config_entry.data[CONF_SERIAL]) as session:
                result = await apply_speeds(session, self.pumps, target, self._progress, on_change)
        except SeasonError as err:
            lines = [f"The switch to {season} stopped: {err}."]
            if err.changed:
                lines.append("Changed: " + ", ".join(err.changed) + ".")
            if err.unchanged:
                lines.append("Not changed: " + ", ".join(err.unchanged) + ".")
            # Without a changed speed the old season still holds, even if a pump was stopped.
            speeds_untouched = not err.changed and not err.uncertain
            self.saved.update(
                unfinished=was_unfinished or not speeds_untouched, left_off=err.left_off
            )
            await self._save()
            if self.saved["unfinished"]:
                lines.append("Press Check speeds, or switch again to finish.")
            self._notify("\n\n".join(lines))
            return
        await self._finished(season)
        running = f" Turned back on: {', '.join(result.restored)}." if result.restored else ""
        self._notify(f"The pumps are set for {season}, and the speeds were read back.{running}")

    async def _check(self) -> None:
        self._progress("Reading the speeds")
        async with self._client.session(self.config_entry.data[CONF_SERIAL]) as session:
            actual = await read_speeds(session, self.pumps)
        if self.saved["unfinished"]:
            likely = [self.saved["target"], self.saved["season"], *SEASONS]
            for season in filter(None, likely):
                if actual == self.speeds(season):
                    await self._finished(season)
                    return
        expected = self.speeds(self.saved["season"])
        self.saved["differences"] = [
            f"{p.name} {kind}: expected {want}, found {found}"
            for p in self.pumps
            for kind in SPEED_KINDS
            if (want := getattr(expected[p.number], kind))
            != (found := getattr(actual[p.number], kind))
        ]
        await self._save()

    async def _finished(self, season: str) -> None:
        if self.saved["season"] != season or self.saved["unfinished"]:
            self.saved["since"] = dt_util.utcnow().isoformat()
        self.saved.update(season=season, unfinished=False, target=None, differences=[])
        await self._save()

    def _notify(self, message: str) -> None:
        persistent_notification.async_create(
            self.hass, message, "Pool season", f"{DOMAIN}_{self.config_entry.entry_id}"
        )
