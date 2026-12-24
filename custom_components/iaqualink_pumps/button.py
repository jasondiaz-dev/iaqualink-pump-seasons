"""Buttons: switch season, check speeds."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SEASONS
from .coordinator import PumpSeasonsConfigEntry, PumpSeasonsCoordinator
from .entity import AlwaysAvailable

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PumpSeasonsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [*(SwitchSeasonButton(coordinator, s) for s in SEASONS), CheckButton(coordinator)]
    )


class SwitchSeasonButton(AlwaysAvailable, ButtonEntity):
    def __init__(self, coordinator: PumpSeasonsCoordinator, season: str) -> None:
        super().__init__(coordinator, f"switch_{season}")
        self._attr_translation_key = f"switch_{season}"
        self._season = season

    async def async_press(self) -> None:
        self.coordinator.start_switch(self._season)


class CheckButton(AlwaysAvailable, ButtonEntity):
    _attr_translation_key = "check"

    def __init__(self, coordinator: PumpSeasonsCoordinator) -> None:
        super().__init__(coordinator, "check")

    async def async_press(self) -> None:
        self.coordinator.start_check()
