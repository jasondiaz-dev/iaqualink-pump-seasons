"""Setup: sign in, find the pumps, choose the starting season."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import CONF_PUMPS, CONF_SEASON, CONF_SERIAL, CONF_SPEEDS, DOMAIN, SEASONS
from .portal.client import Pool, PortalClient
from .portal.errors import AuthError, PortalError, UnsupportedError
from .portal.pumps import PumpRef, Speeds, list_pumps, read_speeds

_PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
_LOGIN = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(TextSelectorConfig(type=TextSelectorType.EMAIL)),
        vol.Required(CONF_PASSWORD): _PASSWORD,
    }
)
_NONE = "none"


def _error_key(err: PortalError) -> str:
    if isinstance(err, AuthError):
        return "invalid_auth"
    if isinstance(err, UnsupportedError):
        return "unsupported"
    return "cannot_connect"


class PumpSeasonsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    def __init__(self) -> None:
        self._login: dict[str, str] = {}
        self._client: PortalClient | None = None
        self._pools: list[Pool] = []
        self._pool: Pool | None = None
        self._pumps: list[PumpRef] = []
        self._speeds: dict[int, Speeds] = {}

    def _new_client(self, login: Mapping[str, str]) -> PortalClient:
        return PortalClient(
            async_create_clientsession(self.hass), login[CONF_EMAIL], login[CONF_PASSWORD]
        )

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            self._login = user_input
            self._client = self._new_client(user_input)
            try:
                self._pools = await self._client.pools()
            except PortalError as err:
                errors["base"] = _error_key(err)
            else:
                if len(self._pools) > 1:
                    return await self.async_step_pool()
                if not self._pools:
                    errors["base"] = "no_pools"
                elif error := await self._scan(self._pools[0]):
                    errors["base"] = error
                else:
                    return await self.async_step_pumps()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _LOGIN, {CONF_EMAIL: (user_input or {}).get(CONF_EMAIL)}
            ),
            errors=errors,
        )

    async def async_step_pool(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            pool = next(p for p in self._pools if p.serial == user_input["pool"])
            if error := await self._scan(pool):
                errors["base"] = error
            else:
                return await self.async_step_pumps()
        options = [SelectOptionDict(value=p.serial, label=p.name) for p in self._pools]
        schema = vol.Schema(
            {vol.Required("pool"): SelectSelector(SelectSelectorConfig(options=options))}
        )
        return self.async_show_form(step_id="pool", data_schema=schema, errors=errors)

    async def _scan(self, pool: Pool) -> str | None:
        """Look at the pumps. Opens screens on the controller but changes nothing."""
        await self.async_set_unique_id(hashlib.sha256(pool.serial.encode()).hexdigest()[:16])
        self._abort_if_unique_id_configured()
        assert self._client
        try:
            async with self._client.session(pool.serial) as session:
                self._pumps = await list_pumps(session)
                self._speeds = await read_speeds(session, self._pumps)
        except PortalError as err:
            return _error_key(err)
        self._pool = pool
        return None

    async def async_step_pumps(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        assert self._pool
        others = [p for p in self._pumps if p.role != "filter"]
        if user_input is not None:
            chosen = user_input.get("second_pump", _NONE)
            pumps = [p for p in self._pumps if p.role == "filter" or str(p.number) == chosen]
            return self.async_create_entry(
                title=self._pool.name,
                data={
                    **self._login,
                    CONF_SERIAL: self._pool.serial,
                    CONF_PUMPS: [asdict(p) for p in pumps],
                    CONF_SPEEDS: {str(p.number): asdict(self._speeds[p.number]) for p in pumps},
                    CONF_SEASON: user_input[CONF_SEASON],
                },
            )
        fields: dict[Any, Any] = {}
        if others:
            fields[vol.Required("second_pump", default=str(others[0].number))] = SelectSelector(
                SelectSelectorConfig(
                    options=[
                        *(
                            SelectOptionDict(
                                value=str(p.number), label=f"{p.name} (pump {p.number})"
                            )
                            for p in others
                        ),
                        SelectOptionDict(value=_NONE, label="—"),
                    ]
                )
            )
        fields[vol.Required(CONF_SEASON)] = SelectSelector(
            SelectSelectorConfig(options=list(SEASONS), translation_key="season")
        )
        return self.async_show_form(step_id="pumps", data_schema=vol.Schema(fields))

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()
        if user_input is not None:
            login = {CONF_EMAIL: entry.data[CONF_EMAIL], **user_input}
            try:
                await self._new_client(login).pools()
            except PortalError as err:
                errors["base"] = _error_key(err)
            else:
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): _PASSWORD}),
            errors=errors,
        )
