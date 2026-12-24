"""Season switching for Jandy AquaLink RS pumps."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import PumpSeasonsConfigEntry, PumpSeasonsCoordinator

PLATFORMS = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.NUMBER, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: PumpSeasonsConfigEntry) -> bool:
    coordinator = PumpSeasonsCoordinator(hass, entry)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # In the background: the season must show at once, also when the portal is slow or down.
    entry.async_create_background_task(hass, coordinator.async_refresh(), "first refresh")
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PumpSeasonsConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
