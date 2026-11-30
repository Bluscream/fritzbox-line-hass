"""Shared entity base: one device per FRITZ!Box."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_HOST, DOMAIN
from .coordinator import FritzLineCoordinator


class FritzLineEntity(CoordinatorEntity[FritzLineCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: FritzLineCoordinator, key: str) -> None:
        super().__init__(coordinator)
        entry = coordinator.entry
        self._attr_unique_id = f"{entry.unique_id or entry.entry_id}_{key}"
        info = coordinator.box_info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=info.get("name", "FRITZ!Box"),
            manufacturer="AVM",
            model=info.get("name"),
            sw_version=info.get("version"),
            hw_version=info.get("hw"),
            configuration_url=str(entry.data[CONF_HOST]),
        )
