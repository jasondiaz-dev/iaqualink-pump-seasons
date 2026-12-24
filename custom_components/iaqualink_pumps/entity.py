"""What all the entities share."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import PumpSeasonsCoordinator


class PumpSeasonsEntity(CoordinatorEntity[PumpSeasonsCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: PumpSeasonsCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Pool pumps",
            manufacturer="Jandy",
            model="AquaLink RS",
        )


class AlwaysAvailable(PumpSeasonsEntity):
    """For things Home Assistant itself knows, which do not need the portal."""

    @property
    def available(self) -> bool:
        return True
