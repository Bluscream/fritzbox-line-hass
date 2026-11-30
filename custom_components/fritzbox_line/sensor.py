"""Sensors. Common ones always; DOCSIS or DSL ones only when the box reports that line type."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from statistics import fmean

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    PERCENTAGE,
    EntityCategory,
    UnitOfDataRate,
    UnitOfInformation,
    UnitOfLength,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType

from . import FritzLineConfigEntry
from .coordinator import FritzLineCoordinator
from .entity import FritzLineEntity
from .models import DocsisChannel, DslValue, LineData, TrafficPeriod, WanConnection

type Attrs = dict[str, object]

UNIT_DBUV = "dBµV"
UNIT_DB = "dB"


@dataclass(frozen=True, kw_only=True)
class LineSensorDescription(SensorEntityDescription):
    value_fn: Callable[[LineData], StateType]
    attrs_fn: Callable[[LineData], Attrs | None] | None = None
    exists_fn: Callable[[LineData], bool] = lambda _: True


# ------------------------------------------------------------------ helpers


def _active(data: LineData) -> WanConnection | None:
    return next((c for c in data.connections if c.active), None)


def _primary(data: LineData) -> WanConnection | None:
    """The main line's connection (not the LTE/USB backup)."""
    line = (data.line_type or "").casefold()
    return next(
        (c for c in data.connections if (c.media_type or "").casefold() == line),
        data.connections[0] if data.connections else None,
    )


def _connections_attrs(data: LineData) -> Attrs:
    return {
        "connections": [asdict(c) for c in data.connections],
        "backup": data.backup,
    }


def _channels(data: LineData, direction: str) -> list[DocsisChannel]:
    return [c for c in data.docsis.channels if c.direction == direction] if data.docsis else []


def _stat(values: list[float | None], fn: Callable[[list[float]], float]) -> float | None:
    present = [v for v in values if v is not None]
    return round(fn(present), 1) if present else None


def _channel_table(data: LineData, direction: str) -> Attrs:
    channels = _channels(data, direction)
    powers = [c.power_level for c in channels]
    return {
        "docsis30_channels": sum(c.docsis_version == "3.0" for c in channels),
        "docsis31_channels": sum(c.docsis_version == "3.1" for c in channels),
        "power_level_min": _stat(powers, min),
        "power_level_max": _stat(powers, max),
        "channels": [
            {k: v for k, v in asdict(c).items() if v not in (None, {}) and k != "direction"}
            for c in channels
        ],
    }


def _sum_errors(data: LineData, attr: str) -> int | None:
    values = [getattr(c, attr) for c in _channels(data, "downstream")]
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _traffic(period: str, field: str) -> Callable[[LineData], StateType]:
    def value(data: LineData) -> StateType:
        stats: TrafficPeriod | None = data.traffic.get(period)
        return getattr(stats, field) if stats else None

    return value


def _traffic_attrs(data: LineData) -> Attrs:
    return {name: asdict(stats) for name, stats in data.traffic.items()}


def _is_cable(data: LineData) -> bool:
    return data.docsis is not None


# ------------------------------------------------------------------ common sensors

COMMON: tuple[LineSensorDescription, ...] = (
    LineSensorDescription(
        key="line_type",
        translation_key="line_type",
        icon="mdi:wan",
        value_fn=lambda d: d.line_type,
        attrs_fn=lambda d: {"model": d.model, "firmware": d.firmware},
    ),
    LineSensorDescription(
        key="active_connection",
        translation_key="active_connection",
        icon="mdi:swap-horizontal",
        value_fn=lambda d: c.media_type if (c := _active(d)) else "none",
        attrs_fn=_connections_attrs,
    ),
    LineSensorDescription(
        key="max_downstream",
        translation_key="max_downstream",
        # Same value as the core FRITZ!Box Tools sensor "max_connection_download_throughput"; enable if that one is not used.
        entity_registry_enabled_default=False,
        icon="mdi:download-network",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: c.max_down_kbit if (c := _active(d)) else None,
    ),
    LineSensorDescription(
        key="max_upstream",
        translation_key="max_upstream",
        # Same value as the core FRITZ!Box Tools sensor "max_connection_upload_throughput"; enable if that one is not used.
        entity_registry_enabled_default=False,
        icon="mdi:upload-network",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.KILOBITS_PER_SECOND,
        suggested_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: c.max_up_kbit if (c := _active(d)) else None,
    ),
    *(
        LineSensorDescription(
            key=f"{field}_{period}",
            translation_key=f"{field}_{period}",
            icon="mdi:download" if field == "received_bytes" else "mdi:upload",
            device_class=SensorDeviceClass.DATA_SIZE,
            native_unit_of_measurement=UnitOfInformation.BYTES,
            suggested_unit_of_measurement=UnitOfInformation.GIGABYTES,
            suggested_display_precision=2,
            state_class=SensorStateClass.TOTAL_INCREASING,
            value_fn=_traffic(period, field),
            attrs_fn=_traffic_attrs if (field, period) == ("received_bytes", "today") else None,
        )
        for period in ("today", "this_month")
        for field in ("received_bytes", "sent_bytes")
    ),
    LineSensorDescription(
        key="online_time_this_month",
        translation_key="online_time_this_month",
        icon="mdi:timer-outline",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.SECONDS,
        suggested_unit_of_measurement=UnitOfTime.HOURS,
        suggested_display_precision=1,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=_traffic("this_month", "online_seconds"),
    ),
    LineSensorDescription(
        key="power_usage",
        translation_key="power_usage",
        icon="mdi:lightning-bolt",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.power.get("total"),
        attrs_fn=lambda d: {k: v for k, v in d.power.items() if k != "total"},
    ),
    LineSensorDescription(
        key="cpu_load",
        translation_key="cpu_load",
        icon="mdi:cpu-64-bit",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.cpu_load,
    ),
    LineSensorDescription(
        key="memory_used",
        translation_key="memory_used",
        icon="mdi:memory",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: round(100 - d.ram_usage["free"], 1) if "free" in d.ram_usage else None,
        attrs_fn=lambda d: dict(d.ram_usage),
    ),
    LineSensorDescription(
        key="mesh_peers",
        translation_key="mesh_peers",
        icon="mdi:access-point-network",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.mesh_peers),
        attrs_fn=lambda d: {"peers": list(d.mesh_peers)},
    ),
    LineSensorDescription(
        key="wan_port_speed",
        translation_key="wan_port_speed",
        icon="mdi:ethernet",
        device_class=SensorDeviceClass.DATA_RATE,
        native_unit_of_measurement=UnitOfDataRate.MEGABITS_PER_SECOND,
        # Port speeds are 1/2.5/10 Gbit; show "2.5 Gbit/s" rather than "2500 Mbit/s".
        suggested_unit_of_measurement=UnitOfDataRate.GIGABITS_PER_SECOND,
        suggested_display_precision=1,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.wan_port_speed,
        exists_fn=lambda d: d.wan_port_speed is not None,
    ),
)

# ------------------------------------------------------------------ telephony / services

SERVICES: tuple[LineSensorDescription, ...] = (
    LineSensorDescription(
        key="missed_calls_today",
        translation_key="missed_calls_today",
        icon="mdi:phone-missed",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.calls.today["missed"] if d.calls else None,
        attrs_fn=lambda d: (
            {
                "today": d.calls.today,
                "last_7_days": d.calls.last_7_days,
                "last_missed": d.calls.last_missed,
            }
            if d.calls
            else None
        ),
        exists_fn=lambda d: d.calls is not None,
    ),
    LineSensorDescription(
        key="dyndns_status",
        translation_key="dyndns_status",
        icon="mdi:dns",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.services.dyndns_ipv4 if d.services else None,
        attrs_fn=lambda d: {"ipv6": d.services.dyndns_ipv6} if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.dyndns_domain_set,
    ),
    LineSensorDescription(
        key="ipv6_prefix",
        translation_key="ipv6_prefix",
        icon="mdi:ip-network",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.services.ipv6_prefix if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.ipv6_prefix is not None,
    ),
    LineSensorDescription(
        key="dns_servers",
        translation_key="dns_servers",
        icon="mdi:dns-outline",
        entity_category=EntityCategory.DIAGNOSTIC,
        # State: how many resolvers use DNS over TLS; the full list is in the attributes.
        value_fn=lambda d: (
            sum(s["type"] == "dns_over_tls" for s in d.services.dns_servers) if d.services else None
        ),
        attrs_fn=lambda d: (
            {
                "servers": [dict(s) for s in d.services.dns_servers],
                "plain": [s["ip"] for s in d.services.dns_servers if s["type"] == "plain"],
                "dns_over_tls": [
                    s["ip"] for s in d.services.dns_servers if s["type"] == "dns_over_tls"
                ],
            }
            if d.services
            else None
        ),
        exists_fn=lambda d: d.services is not None and bool(d.services.dns_servers),
    ),
    LineSensorDescription(
        key="port_forwards",
        translation_key="port_forwards",
        icon="mdi:router-network",
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.services.port_forwards if d.services else None,
        attrs_fn=lambda d: {"upnp": d.services.upnp_forwards} if d.services else None,
        exists_fn=lambda d: d.services is not None,
    ),
    LineSensorDescription(
        key="vpn_connections",
        translation_key="vpn_connections",
        icon="mdi:vpn",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.services.vpn_connected if d.services else None,
        attrs_fn=lambda d: {"configured": d.services.vpn_total} if d.services else None,
        exists_fn=lambda d: d.services is not None and d.services.vpn_total > 0,
    ),
    LineSensorDescription(
        key="dvb_tv_channels",
        translation_key="dvb_tv_channels",
        icon="mdi:television-classic",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.dvb.tv_channels if d.dvb else None,
        attrs_fn=lambda d: (
            {"radio_channels": d.dvb.radio_channels, "network": d.dvb.network} if d.dvb else None
        ),
        exists_fn=lambda d: d.dvb is not None,
    ),
    LineSensorDescription(
        key="dvb_streams",
        translation_key="dvb_streams",
        icon="mdi:television-play",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d.dvb.tuners) - d.dvb.idle_tuners if d.dvb else None,
        attrs_fn=lambda d: {"tuners": list(d.dvb.tuners)} if d.dvb else None,
        exists_fn=lambda d: d.dvb is not None and bool(d.dvb.tuners),
    ),
)

# ------------------------------------------------------------------ cable / DOCSIS

CABLE: tuple[LineSensorDescription, ...] = (
    LineSensorDescription(
        key="cable_state",
        translation_key="cable_state",
        icon="mdi:cable-data",
        value_fn=lambda d: d.docsis.state if d.docsis else None,
        attrs_fn=lambda d: (
            {
                "description": d.docsis.state_text,
                "docsis31_active": d.docsis.docsis31_active,
                "docsis30_active": d.docsis.docsis30_active,
            }
            if d.docsis
            else None
        ),
    ),
    LineSensorDescription(
        key="cmts_vendor",
        translation_key="cmts_vendor",
        icon="mdi:office-building",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.docsis.cmts_vendor if d.docsis else None,
    ),
    LineSensorDescription(
        key="docsis_software",
        translation_key="docsis_software",
        icon="mdi:chip",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.docsis.docsis_software if d.docsis else None,
    ),
    *(
        LineSensorDescription(
            key=f"{direction}_channels",
            translation_key=f"{direction}_channels",
            icon="mdi:format-list-numbered",
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda d, dr=direction: len(_channels(d, dr)),
            attrs_fn=lambda d, dr=direction: _channel_table(d, dr),
        )
        for direction in ("downstream", "upstream")
    ),
    *(
        LineSensorDescription(
            key=f"{direction}_power_level",
            translation_key=f"{direction}_power_level",
            icon="mdi:signal",
            native_unit_of_measurement=UNIT_DBUV,
            suggested_display_precision=1,
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=lambda d, dr=direction: _stat(
                [c.power_level for c in _channels(d, dr)], fmean
            ),
            attrs_fn=lambda d, dr=direction: {
                "min": _stat([c.power_level for c in _channels(d, dr)], min),
                "max": _stat([c.power_level for c in _channels(d, dr)], max),
            },
        )
        for direction in ("downstream", "upstream")
    ),
    LineSensorDescription(
        key="downstream_mer",
        translation_key="downstream_mer",
        icon="mdi:sine-wave",
        native_unit_of_measurement=UNIT_DB,
        suggested_display_precision=1,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _stat([c.mer for c in _channels(d, "downstream")], min),
        attrs_fn=lambda d: {"average": _stat([c.mer for c in _channels(d, "downstream")], fmean)},
    ),
    LineSensorDescription(
        key="corrected_errors",
        translation_key="corrected_errors",
        icon="mdi:alert-circle-check-outline",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: _sum_errors(d, "corrected_errors"),
    ),
    LineSensorDescription(
        key="uncorrectable_errors",
        translation_key="uncorrectable_errors",
        icon="mdi:alert-circle-outline",
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=lambda d: _sum_errors(d, "uncorrectable_errors"),
    ),
)

# ------------------------------------------------------------------ DSL

_DSL_UNITS: dict[str, tuple[SensorDeviceClass | None, str | None]] = {
    "kbit/s": (SensorDeviceClass.DATA_RATE, UnitOfDataRate.KILOBITS_PER_SECOND),
    "ms": (SensorDeviceClass.DURATION, UnitOfTime.MILLISECONDS),
    "m": (SensorDeviceClass.DISTANCE, UnitOfLength.METERS),
    "db": (None, UNIT_DB),
}
_DSL_ICONS = {
    "line_length": "mdi:ruler",
    "attenuation": "mdi:arrow-collapse-down",
    "snr_margin": "mdi:sine-wave",
    "latency": "mdi:timer-outline",
}


def _dsl_descriptions(data: LineData) -> list[LineSensorDescription]:
    """One sensor per reported DSL value and direction: whatever this box/line offers."""
    if data.dsl is None:
        return []
    descriptions: list[LineSensorDescription] = []
    for key, value in data.dsl.values.items():
        device_class, unit = _DSL_UNITS.get((value.unit or "").casefold(), (None, value.unit))
        numeric = any(
            isinstance(v, float) for v in (value.downstream, value.upstream, value.single)
        )
        parts = (
            [("single", "")]
            if value.single is not None
            else [(d, f"_{d}") for d in ("downstream", "upstream") if getattr(value, d) is not None]
        )
        for part, suffix in parts:
            # Known labels are translated; anything else keeps the box's own label.
            naming: dict[str, str] = (
                {"translation_key": f"dsl_{key}{suffix}"}
                if key in _KNOWN_DSL
                else {"name": f"{value.title}{' ' + part if suffix else ''}"}
            )
            descriptions.append(
                LineSensorDescription(
                    key=f"dsl_{key}{suffix}",
                    **naming,
                    icon=_DSL_ICONS.get(key, "mdi:phone-classic"),
                    device_class=device_class if numeric else None,
                    native_unit_of_measurement=unit if numeric else None,
                    state_class=SensorStateClass.MEASUREMENT if numeric else None,
                    value_fn=lambda d, k=key, p=part: _dsl_value(d, k, p),
                    entity_registry_enabled_default=key not in _CORE_FRITZ_DSL,
                )
            )
    descriptions.append(
        LineSensorDescription(
            key="dsl_errors",
            translation_key="dsl_errors",
            icon="mdi:alert-outline",
            state_class=SensorStateClass.MEASUREMENT,
            value_fn=_dsl_crc_15min,
            attrs_fn=lambda d: {
                k: {"downstream": v.downstream, "upstream": v.upstream}
                for k, v in (d.dsl.errors.items() if d.dsl else ())
            },
        )
    )
    return descriptions


# Also provided by the core FRITZ!Box Tools integration (link throughput, noise margin,
# attenuation): created disabled to avoid duplicates; users of this integration alone can enable.
_CORE_FRITZ_DSL = {"current_rate", "snr_margin", "attenuation"}

_KNOWN_DSL = {
    "dslam_rate_max", "dslam_rate_min", "line_capacity", "current_rate", "min_effective_rate",
    "seamless_rate_adaptation", "bitswap", "latency", "inp", "g_inp", "snr_margin",
    "attenuation", "line_length", "profile", "vectoring", "carrier_record",
}  # fmt: skip


def _dsl_value(data: LineData, key: str, part: str) -> StateType:
    value: DslValue | None = data.dsl.values.get(key) if data.dsl else None
    if value is None:
        return None
    return value.single if part == "single" else getattr(value, part)


def _dsl_crc_15min(data: LineData) -> StateType:
    crc = data.dsl.errors.get("crc_errors_last_15_min") if data.dsl else None
    if crc is None:
        return None
    parts = [v for v in (crc.downstream, crc.upstream) if isinstance(v, float)]
    return sum(parts) if parts else None


# ------------------------------------------------------------------ entity


class LineSensor(FritzLineEntity, SensorEntity):
    entity_description: LineSensorDescription

    def __init__(
        self, coordinator: FritzLineCoordinator, description: LineSensorDescription
    ) -> None:
        super().__init__(coordinator, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> StateType:
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> Attrs | None:
        attrs_fn = self.entity_description.attrs_fn
        return attrs_fn(self.coordinator.data) if attrs_fn else None


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FritzLineConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    data = coordinator.data
    descriptions = [
        *(d for d in COMMON if d.exists_fn(data)),
        *(d for d in SERVICES if d.exists_fn(data)),
        *(CABLE if _is_cable(data) else ()),
        *_dsl_descriptions(data),
    ]
    async_add_entities(LineSensor(coordinator, d) for d in descriptions)
