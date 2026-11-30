"""Binary sensors: main line up, and whether the box is running on its backup connection."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import FritzLineConfigEntry
from .coordinator import FritzLineCoordinator
from .entity import FritzLineEntity
from .models import LineData
from .parsers import parse_failover_settings


def _main_line_up(data: LineData) -> bool | None:
    if data.dsl is not None and data.dsl.connected is not None:
        return data.dsl.connected
    line = (data.line_type or "").casefold()
    main = [c for c in data.connections if (c.media_type or "").casefold() == line]
    return any(c.connected for c in main) if main else None


def _on_backup(data: LineData) -> bool | None:
    active = next((c for c in data.connections if c.active), None)
    if active is None or data.line_type is None:
        return None
    return (active.media_type or "").casefold() != data.line_type.casefold()


@dataclass(frozen=True, kw_only=True)
class LineBinaryDescription(BinarySensorEntityDescription):
    value_fn: Callable[[LineData], bool | None]
    exists_fn: Callable[[LineData], bool] = lambda _: True
    attrs_fn: Callable[[LineData], dict[str, object] | None] | None = None


DESCRIPTIONS = (
    LineBinaryDescription(
        key="main_line",
        translation_key="main_line",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=_main_line_up,
    ),
    LineBinaryDescription(
        key="backup_active",
        translation_key="backup_active",
        icon="mdi:sim-alert",
        value_fn=_on_backup,
        exists_fn=lambda d: d.backup is not None,
        # The failover settings (Internet > Ausfallschutz): device, switch-over and switch-back delay.
        attrs_fn=lambda d: parse_failover_settings(d.backup) if d.backup else None,
    ),
    LineBinaryDescription(
        key="backup_ready",
        translation_key="backup_ready",
        icon="mdi:sim",
        value_fn=lambda d: d.services.backup_ready if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.backup_ready is not None,
    ),
    LineBinaryDescription(
        key="rate_shaped",
        translation_key="rate_shaped",
        device_class=BinarySensorDeviceClass.PROBLEM,
        value_fn=lambda d: d.services.rate_shaped if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.rate_shaped is not None,
    ),
    LineBinaryDescription(
        key="myfritz",
        translation_key="myfritz",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda d: d.services.myfritz_connected if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.myfritz_connected is not None,
    ),
)


class LineBinarySensor(FritzLineEntity, BinarySensorEntity):
    entity_description: LineBinaryDescription

    def __init__(
        self, coordinator: FritzLineCoordinator, description: LineBinaryDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        attrs_fn = self.entity_description.attrs_fn
        return attrs_fn(self.coordinator.data) if attrs_fn else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzLineConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        LineBinarySensor(coordinator, d) for d in DESCRIPTIONS if d.exists_fn(coordinator.data)
    )
