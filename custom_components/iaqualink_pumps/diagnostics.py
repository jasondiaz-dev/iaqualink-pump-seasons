"""Diagnostics without any account details."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.core import HomeAssistant

from .const import CONF_PUMPS
from .coordinator import PumpSeasonsConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: PumpSeasonsConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    return {
        "pumps": entry.data[CONF_PUMPS],
        "saved": coordinator.saved,
        "status": asdict(coordinator.data) if coordinator.data else None,
        "last_update_ok": coordinator.last_update_success,
        "job": coordinator.job,
    }
