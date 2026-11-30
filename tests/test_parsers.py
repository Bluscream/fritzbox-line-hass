"""Parser tests against captured (and one hand-written) FRITZ!Box responses."""

from __future__ import annotations

import json
from pathlib import Path

from custom_components.fritzbox_line.parsers import (
    dsl_key,
    number,
    parse_connections,
    parse_docsis,
    parse_dsl,
    parse_mesh,
    parse_power,
    parse_ram,
    parse_traffic,
    parse_wan_port_speed,
)

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict[str, object]:
    data: dict[str, object] = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data


def rest(module: str) -> dict[str, object]:
    section = load("rest_multi.json")[module]
    assert isinstance(section, dict)
    result: dict[str, object] = section["result"]
    return result


def test_number_handles_box_formats() -> None:
    assert number("6.9") == 6.9
    assert number("-1,5") == -1.5
    assert number(12) == 12.0
    assert number("< 1") is None
    assert number(True) is None


def test_docsis_while_line_is_training() -> None:
    info = parse_docsis(load("docOv_training.json")["data"], None)  # type: ignore[arg-type]
    assert info.state == "training"
    assert info.state_text == "Suche nach Downstream-Frequenz"
    assert info.cmts_vendor is None  # "unbekannt" while not registered
    assert info.docsis_software == "7.3.5.3.521"
    assert info.channels == ()


def test_docsis_ready_line() -> None:
    # Captured from a synced 6690 Cable (FRITZ!OS 8.25); the CMTS vendor really is "unbekannt".
    info = parse_docsis(load("docOv_ready.json")["data"], load("docInfo_6690.json")["data"])  # type: ignore[arg-type]
    assert info.state == "ready"
    assert info.state_text == "aktiv"
    assert info.cmts_vendor is None
    assert info.docsis30_active is True and info.docsis31_active is True
    down = [c for c in info.channels if c.direction == "downstream"]
    up = [c for c in info.channels if c.direction == "upstream"]
    assert len(down) == 29 and len(up) == 5


def test_docsis_channels() -> None:
    info = parse_docsis({}, load("docInfo_6690.json")["data"])  # type: ignore[arg-type]
    down = {c.channel_id: c for c in info.channels if c.direction == "downstream"}
    up = {c.channel_id: c for c in info.channels if c.direction == "upstream"}
    # DOCSIS 3.0 reports MSE (negative dB) only; MER is its magnitude.
    sc = down[4]
    assert sc.docsis_version == "3.0" and sc.power_level == 4.9 and sc.mer == 37.4
    assert sc.corrected_errors == 7 and sc.uncorrectable_errors == 0 and sc.frequency == "578.000"
    assert min(c.mer for c in down.values() if c.mer is not None) == 34.9
    ofdm = down[193]
    assert (
        ofdm.docsis_version == "3.1" and ofdm.mer == 39.0 and ofdm.frequency == "134.975 - 324.975"
    )
    assert ofdm.extra == {"plc": 264.0, "fft": "4K"}
    ofdma = up[41]
    assert ofdma.docsis_version == "3.1" and ofdma.extra == {"activesub": 640.0, "fft": "2K"}
    assert up[2].extra == {"multiplex": "ATDMA"}


def test_dsl_values_and_grouped_errors() -> None:
    dsl = parse_dsl(load("dslStat.json")["data"])  # type: ignore[arg-type]
    assert dsl.connected is True
    assert dsl.values["dslam_rate_max"].downstream == 80000.0
    assert dsl.values["line_capacity"].upstream == 39793.0
    assert dsl.values["line_length"].single == 455.0
    assert dsl.values["profile"].single == "17a"
    assert dsl.values["latency"].downstream == "< 1"
    assert dsl.values["snr_margin"].unit == "dB"
    assert dsl.values["g_inp"].downstream == "an"
    assert dsl.errors["errored_seconds"].downstream == 0.0
    assert dsl.errors["corrected_dtu_last_15_min"].downstream == 36.0
    assert "uncorrected_dtu_per_minute" in dsl.errors
    assert "crc_errors_last_15_min" in dsl.errors


def test_dsl_key_english_labels() -> None:
    assert dsl_key("Line Attenuation") == "attenuation"
    assert dsl_key("Approximate line length") == "line_length"
    assert dsl_key("Unknown New Thing") == "unknown_new_thing"


def test_connections_skip_helpers_and_mark_backup() -> None:
    connections = parse_connections(rest("connections"))
    assert [c.name for c in connections] == ["internet", "internet2", "voip+tr069"]
    lte = connections[1]
    assert lte.media_type == "LTE" and lte.active and lte.connected
    assert connections[0].max_down_kbit is None  # 0 while the cable line is down
    assert connections[0].max_up_kbit == 1_000_000


def test_traffic_combines_64bit_halves() -> None:
    traffic = parse_traffic(rest("inetstat"))
    total = traffic["total"]
    assert total.received_bytes == (12292 << 32) + 2120644562
    assert total.online_seconds == 53538328
    assert traffic["today"].sent_bytes == 0


def test_power_mesh_wan_ram() -> None:
    power = parse_power(rest("power"))
    assert power["total"] == 44 and power["wifi"] == 100
    peers = parse_mesh(rest("nexus"))
    assert peers[0]["name"] == "FRITZ!Repeater 3000"
    assert parse_wan_port_speed(rest("eth_ports")) == 2500
    ram = parse_ram(load("ecoStat.json")["data"])  # type: ignore[arg-type]
    assert ram == {"fixed": 33.0, "dynamic": 4.0, "free": 63.0}


def test_calls_counts_without_personal_data() -> None:
    from datetime import date

    from custom_components.fritzbox_line.parsers import parse_calls

    result = {
        "enabled": "true",
        "calls": [
            {"date": "30.11.26 08:00", "call_type": 2, "number": "x", "name": "y"},
            {"date": "30.11.26 07:00", "call_type": 1},
            {"date": "28.11.26 09:50", "call_type": 2},
            {"date": "27.11.26 19:07", "call_type": 4},
            {"date": "01.11.26 10:00", "call_type": 1},
            {"date": "garbage", "call_type": 1},
        ],
    }
    stats = parse_calls(result, date(2026, 11, 30))
    assert stats is not None
    assert stats.today == {"incoming": 1, "missed": 1, "outgoing": 0, "other": 0}
    assert stats.last_7_days == {"incoming": 1, "missed": 2, "outgoing": 1, "other": 0}
    assert stats.last_missed == "2026-11-30T08:00"
    assert parse_calls({"enabled": "false"}, date(2026, 11, 30)) is None


def test_services_from_net_monitor() -> None:
    from custom_components.fritzbox_line.parsers import parse_services

    page = {
        "other": {
            "myfritz": {"connected": True},
            "dyndns": {
                "ipv6state": "no_internet",
                "domain": "example.invalid",
                "ipv4state": "unknown",
            },
            "port_releases": {"ports": {"count": 21}, "upnp": {"count": 1}},
            "vpn": [{"connected": False}, {"connected": True}],
        },
        "connections": [
            {
                "role": "main",
                "active": True,
                "shapedrate": False,
                "ipv4": {
                    "dns": [
                        {"type": "normal", "ip": "192.0.2.53"},
                        {"type": "dot", "ip": "192.0.2.85"},
                    ]
                },
                "ipv6": {
                    "connected": True,
                    "prefix": "2001:db8:1::/64",
                    "dns": [{"type": "dot", "purpose": "standard", "ip": "2001:db8::853"}],
                },
            },
            {"role": "fallback", "active": False, "ready_for_fallback": True},
        ],
    }
    services = parse_services(page)
    assert services.dyndns_domain_set and services.dyndns_ipv4 == "unknown"
    assert services.myfritz_connected is True
    assert (services.port_forwards, services.upnp_forwards) == (21, 1)
    assert (services.vpn_total, services.vpn_connected) == (2, 1)
    assert services.backup_ready is True
    assert services.ipv6_prefix == "2001:db8:1::/64"
    assert services.rate_shaped is False
    assert services.dns_servers == (
        {"ip": "192.0.2.53", "family": "ipv4", "type": "plain"},
        {"ip": "192.0.2.85", "family": "ipv4", "type": "dns_over_tls"},
        {"ip": "2001:db8::853", "family": "ipv6", "type": "dns_over_tls"},
    )
    # No backup configured / no IPv6: both unknown rather than False/empty.
    bare = parse_services({"other": {}, "connections": [{"role": "main", "active": True}]})
    assert bare.backup_ready is None and bare.ipv6_prefix is None


def test_dvb_settings_page() -> None:
    from custom_components.fritzbox_line.parsers import parse_dvb

    info = parse_dvb((FIXTURES / "dvbTun.html").read_text(encoding="utf-8"))
    assert info is not None
    assert (info.network, info.tv_channels, info.radio_channels) == ("Vodafone", 90, 100)
    assert info.tuners == ("Bereit für Übertragung",)
    assert info.idle_tuners == 1
    assert parse_dvb('{"pid": "overview", "sid": "x"}') is None


def test_failover_settings() -> None:
    from custom_components.fritzbox_line.parsers import parse_failover_settings

    settings = parse_failover_settings(load("hybridcfg.json"))
    assert settings == {
        "failover_enabled": True,
        "backup_in_use": True,  # fixture captured while running on LTE
        "mode": "backup",
        "primary": "cable",
        "backup_device": "usb",
        "switch_to_backup_after_s": 180,
        "switch_back_after_s": 1800,
    }


def test_failover_enabled_while_on_main_line() -> None:
    from custom_components.fritzbox_line.parsers import parse_failover_settings

    # Captured back on cable: failover still switched on, backup idle.
    settings = parse_failover_settings({**load("hybridcfg.json"), "backup_active": "0"})
    assert settings["failover_enabled"] is True and settings["backup_in_use"] is False
