"""The speeds for each season. Editing one changes nothing until the next switch."""

from __future__ import annotations

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import REVOLUTIONS_PER_MINUTE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SEASONS, SPEED_KINDS
from .coordinator import PumpSeasonsConfigEntry, PumpSeasonsCoordinator
from .entity import AlwaysAvailable
from .portal.pumps import RPM_MAX, RPM_MIN, PumpRef

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: PumpSeasonsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        SpeedNumber(coordinator, season, pump, kind)
        for season in SEASONS
        for pump in coordinator.pumps
        for kind in SPEED_KINDS
    )


class SpeedNumber(AlwaysAvailable, NumberEntity):
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = RPM_MIN
    _attr_native_max_value = RPM_MAX
    _attr_native_step = 5
    _attr_native_unit_of_measurement = REVOLUTIONS_PER_MINUTE

    def __init__(
        self, coordinator: PumpSeasonsCoordinator, season: str, pump: PumpRef, kind: str
    ) -> None:
        super().__init__(coordinator, f"{season}_{pump.number}_{kind}")
        self._season, self._pump, self._kind = season, pump.number, kind
        self._attr_translation_key = f"{season}_{kind}"
        self._attr_translation_placeholders = {"pump": pump.name}

    @property
    def native_value(self) -> int:
        return getattr(self.coordinator.speeds(self._season)[self._pump], self._kind)

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_speed(self._season, self._pump, self._kind, round(value))
