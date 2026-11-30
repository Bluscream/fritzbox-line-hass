"""Typed snapshot of everything the integration reads from the box."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class DocsisChannel:
    """One downstream or upstream DOCSIS channel as listed on the cable-information page."""

    direction: str  # "downstream" | "upstream"
    docsis_version: str  # "3.0" | "3.1"
    channel_id: int | None
    frequency: str | None  # MHz; DOCSIS 3.1 channels report a range such as "751 - 861"
    modulation: str | None
    power_level: float | None  # dBµV
    mer: float | None  # dB (downstream only)
    latency: float | None  # ms (downstream DOCSIS 3.0)
    corrected_errors: int | None
    uncorrectable_errors: int | None
    extra: dict[str, str | float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DocsisInfo:
    """Cable line state, CMTS details and the channel table."""

    state: str | None  # e.g. "ready", "training"
    state_text: str | None
    cmts_vendor: str | None
    docsis_software: str | None
    docsis31_active: bool | None
    docsis30_active: bool | None
    channels: tuple[DocsisChannel, ...] = ()


@dataclass(frozen=True, slots=True)
class DslValue:
    """One negotiated DSL value; ``downstream``/``upstream`` are None when not reported."""

    title: str
    unit: str | None
    downstream: float | str | None
    upstream: float | str | None
    single: float | str | None = None  # values that have no direction (line length, profile)


@dataclass(frozen=True, slots=True)
class DslInfo:
    """DSL statistics page (``dslStat``)."""

    connected: bool | None
    values: dict[str, DslValue]
    errors: dict[str, DslValue]


@dataclass(frozen=True, slots=True)
class WanConnection:
    """One configured internet connection (cable, DSL, LTE backup, ...)."""

    name: str
    media_type: str | None
    connected: bool
    active: bool
    max_down_kbit: int | None
    max_up_kbit: int | None
    uptime_s: int | None
    connected_since: str | None


@dataclass(frozen=True, slots=True)
class TrafficPeriod:
    """Online counter for one period (the box's own statistics page)."""

    received_bytes: int
    sent_bytes: int
    online_seconds: int
    connections: int


@dataclass(frozen=True, slots=True)
class LineData:
    """Everything one coordinator refresh produced; parts are None when the box lacks them."""

    model: str | None
    firmware: str | None
    line_type: str | None  # "cable" | "dsl" | "fiber" | ...
    docsis: DocsisInfo | None
    dsl: DslInfo | None
    connections: tuple[WanConnection, ...]
    backup: dict[str, str] | None
    traffic: dict[str, TrafficPeriod]
    power: dict[str, int]
    cpu_load: float | None
    ram_usage: dict[str, float]
    mesh_peers: tuple[dict[str, str], ...]
    wan_port_speed: int | None
    calls: CallStats | None = None
    services: OnlineServices | None = None
    dvb: DvbInfo | None = None


@dataclass(frozen=True, slots=True)
class CallStats:
    """Call-list counters. Deliberately no numbers or names (they'd end up in the recorder)."""

    today: dict[str, int]
    last_7_days: dict[str, int]
    last_missed: str | None


@dataclass(frozen=True, slots=True)
class OnlineServices:
    """Online-Monitor extras: DynDNS, MyFRITZ!, VPN, port forwards."""

    dyndns_domain_set: bool
    dyndns_ipv4: str | None
    dyndns_ipv6: str | None
    myfritz_connected: bool | None
    port_forwards: int | None
    upnp_forwards: int | None
    vpn_total: int
    vpn_connected: int
    backup_ready: bool | None  # fallback connection reports it can take over right now
    ipv6_prefix: str | None  # delegated prefix of the active connection, e.g. "2a02:…::/64"
    dns_servers: tuple[dict[str, str], ...]  # active connection: {"ip", "family", "type"}
    rate_shaped: bool | None  # provider shapes (throttles) the active connection


@dataclass(frozen=True, slots=True)
class DvbInfo:
    """DVB-C (cable TV) status from the Live-TV settings page."""

    network: str | None
    tv_channels: int | None
    radio_channels: int | None
    tuners: tuple[str, ...]  # one status text per tuner, e.g. "Bereit für Übertragung"
    idle_tuners: int
