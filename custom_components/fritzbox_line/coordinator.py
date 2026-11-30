"""Poll the box and assemble one :class:`LineData` snapshot per refresh."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import FritzAuthError, FritzError, FritzPageUnavailableError, FritzWebClient
from .const import (
    CONF_SCAN_INTERVAL,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    EVENT_ACTIVE_CONNECTION_CHANGED,
    EVENT_LINE_STATE_CHANGED,
    MIN_SCAN_INTERVAL,
)
from .models import DocsisInfo, DslInfo, DvbInfo, LineData, WanConnection
from .parsers import (
    last_series_value,
    parse_calls,
    parse_connections,
    parse_docsis,
    parse_dsl,
    parse_dvb,
    parse_mesh,
    parse_power,
    parse_ram,
    parse_services,
    parse_traffic,
    parse_wan_port_speed,
    text,
)

_LOGGER = logging.getLogger(__name__)

_REST_MODULES = "connections,inetstat,power,eth_ports,nexus"


class FritzLineCoordinator(DataUpdateCoordinator[LineData]):
    """Fetch only what this box offers; optional modules never fail the whole refresh."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: FritzWebClient,
        box_info: Mapping[str, str],
    ) -> None:
        self.client = client
        self.entry = entry
        self.box_info = dict(box_info)
        self._unavailable: set[str] = set()
        self._last_active_medium: str | None = None
        self._last_line_state: str | None = None
        interval = max(
            MIN_SCAN_INTERVAL, int(entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} ({entry.title})",
            update_interval=timedelta(seconds=interval),
        )

    async def _async_update_data(self) -> LineData:
        try:
            rest = await self.client.async_rest("generic/multi", ui=_REST_MODULES)
            backup = await self._optional_rest("generic/hybridcfg")
            docsis = await self._docsis()
            dsl = await self._dsl()
            eco = await self._optional_page("ecoStat")
            calls = await self._optional_rest("dino/phonecalls")
            net_monitor = await self._optional_page("netMoni")
            dvb = await self._dvb()
        except FritzAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except FritzError as err:
            raise UpdateFailed(f"FRITZ!Box did not answer: {err}") from err

        connections = parse_connections(_result(rest, "connections"))
        data = LineData(
            model=self.box_info.get("name"),
            firmware=self.box_info.get("version"),
            line_type=_line_type(backup, docsis, dsl, connections),
            docsis=docsis,
            dsl=dsl,
            connections=connections,
            backup={k: str(v) for k, v in backup.items()} if backup else None,
            traffic=parse_traffic(_result(rest, "inetstat")),
            power=parse_power(_result(rest, "power")),
            cpu_load=last_series_value(_section(eco, "cpuutil").get("series")) if eco else None,
            ram_usage=parse_ram(eco) if eco else {},
            mesh_peers=parse_mesh(_result(rest, "nexus")),
            wan_port_speed=parse_wan_port_speed(_result(rest, "eth_ports")),
            calls=parse_calls(calls, dt_util.now().date()) if calls else None,
            services=parse_services(net_monitor) if net_monitor else None,
            dvb=dvb,
        )
        self._fire_transitions(data)
        return data

    async def _docsis(self) -> DocsisInfo | None:
        overview = await self._optional_page("docOv")
        if overview is None:
            return None
        channels = await self._optional_page("docInfo")
        return parse_docsis(overview, channels)

    async def _dvb(self) -> DvbInfo | None:
        """Live-TV status. Read-only page; never touch ``dvb/tuner.lua`` (it starts a scan)."""
        if "dvbTun" in self._unavailable:
            return None
        info = parse_dvb(await self.client.async_page_html("dvbTun"))
        if info is None:
            self._unavailable.add("dvbTun")
        return info

    async def _dsl(self) -> DslInfo | None:
        page = await self._optional_page("dslStat")
        return parse_dsl(page) if page is not None else None

    async def _optional_page(self, page: str) -> Mapping[str, object] | None:
        if page in self._unavailable:
            return None
        try:
            return await self.client.async_page(page)
        except FritzPageUnavailableError:
            _LOGGER.debug("Page %s is not offered by this box; skipping it from now on", page)
            self._unavailable.add(page)
            return None

    async def _optional_rest(self, path: str) -> Mapping[str, object] | None:
        if path in self._unavailable:
            return None
        try:
            return await self.client.async_rest(path)
        except FritzPageUnavailableError:
            self._unavailable.add(path)
            return None

    def _fire_transitions(self, data: LineData) -> None:
        """Events for failover (cable ↔ LTE) and line (re)sync; never on the first sample."""
        active = next((c for c in data.connections if c.active), None)
        medium = active.media_type if active else None
        if self._last_active_medium is not None and medium != self._last_active_medium:
            self.hass.bus.async_fire(
                EVENT_ACTIVE_CONNECTION_CHANGED,
                {
                    "entry_id": self.entry.entry_id,
                    "previous": self._last_active_medium,
                    "current": medium,
                    "connection": active.name if active else None,
                },
            )
        self._last_active_medium = medium or self._last_active_medium

        state = data.docsis.state if data.docsis else None
        if data.dsl and data.dsl.connected is not None:
            state = "connected" if data.dsl.connected else "disconnected"
        if (
            self._last_line_state is not None
            and state is not None
            and state != self._last_line_state
        ):
            self.hass.bus.async_fire(
                EVENT_LINE_STATE_CHANGED,
                {
                    "entry_id": self.entry.entry_id,
                    "line_type": data.line_type,
                    "previous": self._last_line_state,
                    "current": state,
                },
            )
        self._last_line_state = state or self._last_line_state


def _section(data: Mapping[str, object] | None, key: str) -> Mapping[str, object]:
    value = data.get(key) if data else None
    return value if isinstance(value, Mapping) else {}


def _result(rest: Mapping[str, object], module: str) -> Mapping[str, object]:
    return _section(_section(rest, module), "result")


def _line_type(
    backup: Mapping[str, object] | None,
    docsis: DocsisInfo | None,
    dsl: DslInfo | None,
    connections: tuple[WanConnection, ...],
) -> str | None:
    primary = text(backup.get("primary")) if backup else None
    if primary:
        return primary.casefold()
    if docsis is not None:
        return "cable"
    if dsl is not None:
        return "dsl"
    media = next((c.media_type for c in connections if c.media_type), None)
    return media.casefold() if media else None
