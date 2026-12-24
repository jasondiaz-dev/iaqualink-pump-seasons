"""Warns when the controller does not hold the season's speeds."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import PumpSeasonsConfigEntry, PumpSeasonsCoordinator
from .entity import AlwaysAvailable

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PumpSeasonsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities([MismatchSensor(entry.runtime_data)])


class MismatchSensor(AlwaysAvailable, BinarySensorEntity):
    _attr_translation_key = "mismatch"
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: PumpSeasonsCoordinator) -> None:
        super().__init__(coordinator, "mismatch")

    @property
    def is_on(self) -> bool:
        return bool(self.coordinator.saved["differences"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"differences": self.coordinator.saved["differences"]}
