"""The season, and live speed and power for each pump."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import REVOLUTIONS_PER_MINUTE, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SEASONS, UNFINISHED
from .coordinator import PumpSeasonsConfigEntry, PumpSeasonsCoordinator
from .entity import AlwaysAvailable, PumpSeasonsEntity
from .portal.pumps import PumpRef

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PumpSeasonsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [SeasonSensor(coordinator)]
    for pump in coordinator.pumps:
        entities += [PumpSensor(coordinator, pump, "rpm"), PumpSensor(coordinator, pump, "watts")]
    async_add_entities(entities)


class SeasonSensor(AlwaysAvailable, SensorEntity):
    _attr_translation_key = "season"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [*SEASONS, UNFINISHED]

    def __init__(self, coordinator: PumpSeasonsCoordinator) -> None:
        super().__init__(coordinator, "season")

    @property
    def native_value(self) -> str:
        return self.coordinator.season

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        saved = self.coordinator.saved
        return {
            "since": saved["since"],
            "progress": self.coordinator.job,
            "pumps_left_off": saved["left_off"],
        }


class PumpSensor(PumpSeasonsEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: PumpSeasonsCoordinator, pump: PumpRef, kind: str) -> None:
        super().__init__(coordinator, f"{pump.number}_{kind}")
        self._pump = pump.number
        self._kind = kind
        self._attr_translation_key = f"pump_{kind}"
        self._attr_translation_placeholders = {"pump": pump.name}
        if kind == "watts":
            self._attr_device_class = SensorDeviceClass.POWER
            self._attr_native_unit_of_measurement = UnitOfPower.WATT
        else:
            self._attr_native_unit_of_measurement = REVOLUTIONS_PER_MINUTE

    @property
    def available(self) -> bool:
        return super().available and self.coordinator.data is not None

    @property
    def native_value(self) -> int | None:
        """0 when off; unknown while priming (speed) or when the pump does not answer."""
        pump = self.coordinator.data.pumps.get(self._pump)
        return 0 if pump is None else getattr(pump, self._kind)
