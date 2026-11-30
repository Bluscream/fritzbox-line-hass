"""Turn raw web-UI/REST payloads into the typed models. Pure functions, no I/O."""

from __future__ import annotations

import html
import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime

from .models import (
    CallStats,
    DocsisChannel,
    DocsisInfo,
    DslInfo,
    DslValue,
    DvbInfo,
    OnlineServices,
    TrafficPeriod,
    WanConnection,
)

type Json = Mapping[str, object]

_NUMBER = re.compile(r"^-?\d+(?:[.,]\d+)?$")


def number(value: object) -> float | None:
    """Parse the box's numeric strings ("6.9", "-1,5", 12); anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and _NUMBER.match(value.strip()):
        return float(value.strip().replace(",", "."))
    return None


def integer(value: object) -> int | None:
    parsed = number(value)
    return int(parsed) if parsed is not None else None


def text(value: object) -> str | None:
    if isinstance(value, (str, int, float)) and not isinstance(value, bool):
        stripped = str(value).strip()
        return stripped or None
    return None


def _obj(value: object) -> Json:
    return value if isinstance(value, Mapping) else {}


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def slug(title: str) -> str:
    """Stable ASCII key from a (possibly German) UI label."""
    folded = title.casefold()
    for umlaut, ascii_ in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        folded = folded.replace(umlaut, ascii_)
    return re.sub(r"[^a-z0-9]+", "_", folded).strip("_")


# ---------------------------------------------------------------- cable (DOCSIS)

# Labels on docOv are localised; match both languages.
_CMTS_LABELS = ("cmts-hersteller", "cmts vendor", "cmts manufacturer")
_DOCSIS_SW_LABELS = ("docsis-software-version", "docsis software version")
_CHANNEL_FIELDS = {
    "channelID",
    "frequency",
    "modulation",
    "powerLevel",
    "mer",
    "latency",
    "corrErrors",
    "nonCorrErrors",
}


def _detail(details: Iterable[object], labels: tuple[str, ...]) -> str | None:
    for item in details:
        entry = _obj(item)
        label = (text(entry.get("text")) or "").casefold().rstrip(":")
        if label in labels:
            value = text(entry.get("value"))
            # "unbekannt"/"unknown" while the line is not registered.
            return None if value is None or value.casefold() in ("unbekannt", "unknown") else value
    return None


def parse_docsis(overview: Json, channel_page: Json | None) -> DocsisInfo:
    """Combine ``docOv`` (state, CMTS) and ``docInfo`` (channels)."""
    data = _obj(overview.get("connectionData"))
    lines = _list(data.get("line"))
    first_line = _obj(lines[0]) if lines else {}
    bands = _obj(data.get("frequencyBand"))
    left = _list(_obj(data.get("infoLeft")).get("details"))
    right = _list(_obj(data.get("infoRight")).get("details"))
    return DocsisInfo(
        state=text(first_line.get("state")),
        # While training the box sends a stateTitle; once ready only trainState ("aktiv").
        state_text=(
            text(first_line.get("stateTitle")) or text(first_line.get("trainState")) or ""
        ).strip(" .")
        or None,
        cmts_vendor=_detail(right, _CMTS_LABELS),
        docsis_software=_detail(left, _DOCSIS_SW_LABELS),
        docsis31_active=_bool_or_none(bands.get("docsis3_1")),
        docsis30_active=_bool_or_none(bands.get("docsis3_0")),
        channels=tuple(_parse_channels(channel_page or {})),
    )


def _bool_or_none(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _mer(channel: Json) -> float | None:
    """MER in dB. DOCSIS 3.1 channels report ``mer``; 3.0 channels only ``mse`` (negative dB)."""
    if (mer := number(channel.get("mer"))) is not None:
        return mer
    mse = number(channel.get("mse"))
    return None if mse is None else abs(mse)


def _parse_channels(page: Json) -> Iterable[DocsisChannel]:
    for direction, key in (("downstream", "channelDs"), ("upstream", "channelUs")):
        groups = _obj(page.get(key))
        for version_key, version in (("docsis30", "3.0"), ("docsis31", "3.1")):
            for raw in _list(groups.get(version_key)):
                channel = _obj(raw)
                extra: dict[str, str | float] = {}
                for name, value in channel.items():
                    if name in _CHANNEL_FIELDS:
                        continue
                    parsed = number(value)
                    if parsed is not None:
                        extra[name] = parsed
                    elif (as_text := text(value)) is not None:
                        extra[name] = as_text
                yield DocsisChannel(
                    direction=direction,
                    docsis_version=version,
                    channel_id=integer(channel.get("channelID")),
                    frequency=text(channel.get("frequency")),
                    modulation=text(channel.get("modulation")),
                    power_level=number(channel.get("powerLevel")),
                    mer=_mer(channel),
                    latency=number(channel.get("latency")),
                    corrected_errors=integer(channel.get("corrErrors")),
                    uncorrectable_errors=integer(channel.get("nonCorrErrors")),
                    extra=extra,
                )


# ---------------------------------------------------------------- DSL

# (stable key, label fragments in German/English). Order matters: first match wins.
_DSL_KEYS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("dslam_rate_max", ("dslam-datenrate max", "dslam datarate max", "dslam data rate max")),
    ("dslam_rate_min", ("dslam-datenrate min", "dslam datarate min", "dslam data rate min")),
    ("line_capacity", ("leitungskapazit", "line capacity", "attainable")),
    ("min_effective_rate", ("min effektive", "min. effektive", "min effective", "min. effective")),
    ("current_rate", ("aktuelle datenrate", "current data rate", "actual data rate")),
    ("seamless_rate_adaptation", ("nahtlose", "seamless")),
    ("bitswap", ("bitswap",)),
    ("latency", ("latenz", "latency")),
    ("g_inp", ("g.inp",)),
    ("inp", ("(inp)", "impuls", "impulse")),
    ("snr_margin", ("abstandsmarge", "snr", "noise margin", "signal-to-noise")),
    ("attenuation", ("dämpfung", "daempfung", "attenuation")),
    ("line_length", ("leitungslänge", "leitungslaenge", "line length", "loop length")),
    ("profile", ("profil",)),
    ("vectoring", ("vector",)),
    ("carrier_record", ("trägersatz", "traegersatz", "carrier record", "carrier set")),
)


def dsl_key(title: str) -> str:
    folded = title.casefold()
    for key, fragments in _DSL_KEYS:
        if any(fragment in folded for fragment in fragments):
            return key
    return slug(title)


def _dsl_value(title: str, unit: object, raw: object) -> DslValue | None:
    values = _list(raw)
    if not values:
        return None
    first = values[0]
    if isinstance(first, Mapping):
        return DslValue(
            title=title,
            unit=text(unit),
            downstream=_value(first.get("ds")),
            upstream=_value(first.get("us")),
        )
    return DslValue(
        title=title, unit=text(unit), downstream=None, upstream=None, single=_value(first)
    )


def _value(raw: object) -> float | str | None:
    parsed = number(raw)
    return parsed if parsed is not None else text(raw)


def parse_dsl(page: Json) -> DslInfo:
    """Parse ``dslStat``: negotiated values plus the grouped error counters."""
    values: dict[str, DslValue] = {}
    for raw in _list(page.get("negotiatedValues")):
        row = _obj(raw)
        title = text(row.get("title"))
        if title is None:
            continue
        value = _dsl_value(title, row.get("unit"), row.get("val"))
        if value is not None:
            values[dsl_key(title)] = value

    errors: dict[str, DslValue] = {}
    group = ""
    for raw in _list(page.get("errorCounters")):
        row = _obj(raw)
        title = text(row.get("title"))
        if title is None:
            group = ""
            continue
        value = _dsl_value(title, row.get("unit"), row.get("val"))
        if value is None:  # a heading such as "Nicht behebbare Fehler (CRC)"
            group = title
            continue
        errors[_error_key(group, title)] = value

    connected = page.get("isConnected")
    return DslInfo(
        connected=connected if isinstance(connected, bool) else None,
        values=values,
        errors=errors,
    )


def _error_key(group: str, title: str) -> str:
    label = f"{group} {title}".casefold()
    if "(ses)" in label:
        return "severely_errored_seconds"
    if "(es)" in label:
        return "errored_seconds"
    period = (
        "last_15_min"
        if "15" in title
        else "per_minute"
        if "minute" in title.casefold()
        else slug(title)
    )
    if "crc" in label:
        return f"crc_errors_{period}"
    if "unkorr" in label or "uncorr" in label:
        return f"uncorrected_dtu_{period}"
    if "korr" in label or "corr" in label:
        return f"corrected_dtu_{period}"
    return slug(label)


# ---------------------------------------------------------------- REST modules


def parse_connections(result: Json) -> tuple[WanConnection, ...]:
    connections: list[WanConnection] = []
    for raw in _list(result.get("connection")):
        row = _obj(raw)
        name = text(row.get("name"))
        media = text(row.get("media_type"))
        if name is None or media is None:  # VPN/IPsec helper connections have no medium
            continue
        date, time = text(row.get("conn_date")), text(row.get("conn_time"))
        connections.append(
            WanConnection(
                name=name,
                media_type=media,
                connected=row.get("ip4_connstatus") == "connected"
                or row.get("ip6_connstatus") == "connected",
                active=row.get("is_active_internet_connection") == "1",
                max_down_kbit=_positive(row.get("max_speed_down")),
                max_up_kbit=_positive(row.get("max_speed_up")),
                uptime_s=integer(row.get("ip4_uptime")),
                connected_since=f"{date} {time}" if date and time else None,
            )
        )
    return tuple(connections)


def _positive(value: object) -> int | None:
    parsed = integer(value)
    return parsed if parsed else None


_TRAFFIC_PERIODS = {
    "Today": "today",
    "Yesterday": "yesterday",
    "ThisWeek": "this_week",
    "LastWeek": "last_week",
    "ThisMonth": "this_month",
    "LastMonth": "last_month",
    "Total": "total",
}


def parse_traffic(result: Json) -> dict[str, TrafficPeriod]:
    """``inetstat``: 64-bit counters split into High/Low 32-bit halves."""
    periods: dict[str, TrafficPeriod] = {}
    for raw_key, key in _TRAFFIC_PERIODS.items():
        rows = _list(result.get(raw_key))
        if not rows:
            continue
        row = _obj(rows[0])
        periods[key] = TrafficPeriod(
            received_bytes=_u64(row, "BytesReceived"),
            sent_bytes=_u64(row, "BytesSent"),
            online_seconds=integer(row.get("PhyConnTimeOutgoing")) or 0,
            connections=integer(row.get("OutgoingCalls")) or 0,
        )
    return periods


def _u64(row: Json, prefix: str) -> int:
    return ((integer(row.get(f"{prefix}High")) or 0) << 32) + (
        integer(row.get(f"{prefix}Low")) or 0
    )


_POWER_PARTS = {
    "sum": "total",
    "system": "system",
    "wlan": "wifi",
    "usbhost": "usb",
    "lte": "lte",
    "dsp": "telephony_dsp",
    "ab": "analog_phones",
}


def parse_power(result: Json) -> dict[str, int]:
    """``power``: current share of maximum power draw per component, in percent."""
    power: dict[str, int] = {}
    for raw_key, key in _POWER_PARTS.items():
        value = integer(result.get(f"rate_{raw_key}act"))
        if value is not None:
            power[key] = value
    return power


def parse_mesh(result: Json) -> tuple[dict[str, str], ...]:
    peers: list[dict[str, str]] = []
    for group in _list(result.get("peers")):
        for raw in _list(_obj(group).get("peer")):
            peer = _obj(raw)
            peers.append(
                {
                    "name": text(peer.get("product_name")) or "unknown",
                    "firmware": text(peer.get("firmware_version")) or "",
                    "connected": "yes" if peer.get("connected") == "1" else "no",
                }
            )
    return tuple(peers)


def parse_wan_port_speed(result: Json) -> int | None:
    for raw in _list(result.get("eth")):
        port = _obj(raw)
        if port.get("function") == "wan" and port.get("carrier") == "1":
            return integer(port.get("speed"))
    return None


def last_series_value(series: object, index: int = 0) -> float | None:
    """Latest sample of an ``ecoStat`` series (they hold one value per interval)."""
    rows = _list(series)
    if len(rows) <= index:
        return None
    values = _list(rows[index])
    return number(values[-1]) if values else None


def parse_ram(page: Json) -> dict[str, float]:
    """``ecoStat.ramusage``: fixed / dynamic / free share of RAM in percent."""
    series = _obj(page.get("ramusage")).get("series")
    result: dict[str, float] = {}
    for index, key in enumerate(("fixed", "dynamic", "free")):
        value = last_series_value(series, index)
        if value is not None:
            result[key] = value
    return result


# ---------------------------------------------------------------- telephony / online services

# dino/phonecalls call_type, verified against a real list: 1 answered incoming (has duration and
# port), 2 missed (no duration, no port), 4 outgoing (duration, port). 3 is rare and ambiguous.
_CALL_TYPES = {1: "incoming", 2: "missed", 4: "outgoing"}


def parse_calls(result: Json, today: date) -> CallStats | None:
    """Count calls per type for today and the last 7 days (box dates are ``dd.mm.yy HH:MM``)."""
    if result.get("enabled") not in ("true", True):
        return None
    zero = {"incoming": 0, "missed": 0, "outgoing": 0, "other": 0}
    today_counts, week_counts = dict(zero), dict(zero)
    last_missed: datetime | None = None
    for raw in _list(result.get("calls")):
        call = _obj(raw)
        try:
            when = datetime.strptime(str(call.get("date")), "%d.%m.%y %H:%M")
        except ValueError:
            continue
        kind = _CALL_TYPES.get(integer(call.get("call_type")) or 0, "other")
        if kind == "missed" and (last_missed is None or when > last_missed):
            last_missed = when
        age = (today - when.date()).days
        if 0 <= age < 7:
            week_counts[kind] += 1
            if age == 0:
                today_counts[kind] += 1
    return CallStats(
        today=today_counts,
        last_7_days=week_counts,
        last_missed=last_missed.isoformat(timespec="minutes") if last_missed else None,
    )


def parse_services(net_monitor: Json) -> OnlineServices:
    """``netMoni.other``: DynDNS/MyFRITZ!/VPN/port-forward status as the Online-Monitor shows it."""
    other = _obj(net_monitor.get("other"))
    dyndns = _obj(other.get("dyndns"))
    myfritz = _obj(other.get("myfritz"))
    releases = _obj(other.get("port_releases"))
    vpns = [_obj(v) for v in _list(other.get("vpn"))]
    connected = myfritz.get("connected")
    connections = [_obj(c) for c in _list(net_monitor.get("connections"))]
    fallback = next((c for c in connections if c.get("role") == "fallback"), None)
    ready = fallback.get("ready_for_fallback") if fallback else None
    active = next((c for c in connections if c.get("active") is True), None)
    prefix = text(_obj(active.get("ipv6")).get("prefix")) if active else None
    shaped = active.get("shapedrate") if active else None
    return OnlineServices(
        dyndns_domain_set=bool(text(dyndns.get("domain"))),
        dyndns_ipv4=text(dyndns.get("ipv4state")),
        dyndns_ipv6=text(dyndns.get("ipv6state")),
        myfritz_connected=connected if isinstance(connected, bool) else None,
        port_forwards=integer(_obj(releases.get("ports")).get("count")),
        upnp_forwards=integer(_obj(releases.get("upnp")).get("count")),
        vpn_total=len(vpns),
        vpn_connected=sum(v.get("connected") is True for v in vpns),
        backup_ready=ready if isinstance(ready, bool) else None,
        ipv6_prefix=prefix,
        dns_servers=tuple(_dns_servers(active)) if active else (),
        rate_shaped=shaped if isinstance(shaped, bool) else None,
    )


def parse_failover_settings(hybrid: Mapping[str, object]) -> dict[str, object]:
    """``generic/hybridcfg`` as the "Internet > Ausfallschutz" page shows it."""
    mode = text(hybrid.get("mode"))
    return {
        # "mode" is "backup" while failover is switched on; "backup_active" only says whether the
        # backup is carrying traffic right now (1 on LTE, 0 back on the main line).
        "failover_enabled": mode == "backup",
        "backup_in_use": text(hybrid.get("backup_active")) == "1",
        "mode": mode,
        "primary": text(hybrid.get("primary")),
        "backup_device": text(hybrid.get("secondary")),  # "usb" or "LAN:n"
        "switch_to_backup_after_s": integer(hybrid.get("backup_downtime")),
        "switch_back_after_s": integer(hybrid.get("backup_reverttime")),
    }


# "normal" = plain DNS over UDP/TCP, "dot" = DNS over TLS.
_DNS_TYPES = {"normal": "plain", "dot": "dns_over_tls"}


def _dns_servers(connection: Json) -> Iterable[dict[str, str]]:
    for family in ("ipv4", "ipv6"):
        for raw in _list(_obj(connection.get(family)).get("dns")):
            entry = _obj(raw)
            if (ip := text(entry.get("ip"))) is None:
                continue
            kind = text(entry.get("type")) or ""
            yield {"ip": ip, "family": family, "type": _DNS_TYPES.get(kind, kind or "unknown")}


# ---------------------------------------------------------------- DVB-C

_CHANNEL_DATA = re.compile(r"let channelData = \{([^}]*)\}")
_CHANNEL_FIELD = re.compile(r'(\w+)\s*:\s*"([^"]*)"')
_TUNER_BLOCK = re.compile(
    r'id="uiTunerTable\d+"[^>]*>(.*?)(?=<div id="uiTunerTable\d+"|<button|</form>)', re.S
)
_TAG = re.compile(r"<[^>]+>")
# "Ready for transmission" in the languages the box ships; anything else means streaming.
_TUNER_IDLE = ("bereit für übertragung", "ready for transmission", "ready for transfer")


def parse_dvb(page_html: str) -> DvbInfo | None:
    """Parse the ``dvbTun`` page (server-rendered HTML). None when DVB-C is not enabled."""
    fields: dict[str, str] = {}
    if match := _CHANNEL_DATA.search(page_html):
        fields = dict(_CHANNEL_FIELD.findall(match[1]))
    tuners = tuple(
        " ".join(html.unescape(_TAG.sub(" ", block)).split())
        for block in _TUNER_BLOCK.findall(page_html)
    )
    if not fields and not tuners:
        return None
    return DvbInfo(
        network=text(fields.get("network")),
        tv_channels=integer(fields.get("tv_services")),
        radio_channels=integer(fields.get("radio_services")),
        tuners=tuners,
        idle_tuners=sum(any(idle in t.casefold() for idle in _TUNER_IDLE) for t in tuners),
    )
