# FRITZ!Box Line Monitor for Home Assistant

A native Home Assistant integration that reads what the FRITZ!Box **web interface** shows but
TR-064 (and therefore HA's core *FRITZ!Box Tools* integration) does not: DOCSIS cable or DSL
line details, CMTS information, failover to an LTE/USB backup, the box's own traffic history,
power draw and memory use. No MQTT, no add-on, no cloud.

It replaces the old MQTT script `fritzbox-extended-stats-mqtt` (DSL statistics only) and
complements, rather than replaces, the core FRITZ!Box integration.

## What it detects

The integration asks the box which pages it offers and only creates matching sensors:

| Box / line | Extra sensors |
|---|---|
| **Cable** (e.g. 6690, 6660) | cable state, CMTS vendor, DOCSIS software, downstream/upstream channel count (full channel table as attributes), average power level (min/max as attributes), worst downstream MER, corrected / uncorrectable errors |
| **DSL** (e.g. 7590, 7530) | one sensor per value the DSL statistics page reports, split into downstream/upstream: DSLAM max/min rate, line capacity, current rate, SNR margin, attenuation, approximate line length, latency, INP, G.INP, bitswap, profile, vectoring … plus CRC/ES/SES/DTU error counters |
| **DVB-C enabled** (cable boxes with Live-TV) | DVB-C TV stations (radio stations and network as attributes), Live-TV streams (per-tuner status as attributes) |
| **Every box** | line type, active connection (e.g. `Cable` / `LTE`), max downstream/upstream of the active connection, received/sent today and this month, online time this month, power usage (per component as attributes), CPU load, memory used, mesh peers, WAN port link speed |

Binary sensors: **Main line** (connectivity) and **Running on backup connection**, created when
a backup (LTE stick/mobile) is configured.

Sensors that duplicate the core *FRITZ!Box Tools* integration are created **disabled**: max
downstream/upstream (= its "Max connection throughput") and, on DSL, current rate, SNR margin and
attenuation (= its link throughput, noise margin and power attenuation). Enable them under the
device if you don't use the core integration.

### Events

| Event | When |
|---|---|
| `fritzbox_line_active_connection_changed` | the box fails over (e.g. `Cable` → `LTE`) or back; `previous`, `current`, `connection` |
| `fritzbox_line_line_state_changed` | the cable/DSL line state changes (e.g. `training` → `ready`); `line_type`, `previous`, `current` |

```yaml
triggers:
  - trigger: event
    event_type: fritzbox_line_active_connection_changed
actions:
  - action: notify.notify
    data:
      message: "Internet now via {{ trigger.event.data.current }} (was {{ trigger.event.data.previous }})"
```

## Installation

### Marketplace (formerly HACS)

[![Open your Home Assistant instance and open this repository in the Marketplace.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Bluscream&repository=fritzbox-line-hass&category=integration)

Or **Settings → Marketplace → ⋮ → Custom repositories**, add
`https://github.com/Bluscream/fritzbox-line-hass` as **Integration**, install, restart.

### Manual

Copy `custom_components/fritzbox_line` to `<config>/custom_components/` and restart.

### Setup

[![Start setting up FRITZ!Box Line Monitor.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=fritzbox_line)

Enter the box address (`https://192.168.178.1` by default), and a FRITZ!Box user with
permission to view settings (*System → FRITZ!Box Users*). The box's HTTPS certificate is
self-signed, so certificate checking is off by default.

## How it works

- Login: the web UI's PBKDF2 challenge (`login_sid.lua?version=2`, FRITZ!OS 7.24+). One session
  is kept and renewed when it expires; it is logged out when the integration unloads.
- Data: `data.lua` pages `docOv`, `docInfo`, `dslStat`, `ecoStat` and the FRITZ!OS 8 REST API
  `/api/v0/generic/…` (`connections`, `inetstat`, `power`, `eth_ports`, `nexus`, `hybridcfg`).
  Pages a box doesn't offer are probed once and then skipped.
- Model, firmware and serial come from the public `jason_boxinfo.xml`.
- Default polling every 120 s (minimum 30 s): the web UI is slow and each refresh is about five
  requests.

## Development

```bash
pytest -q tests          # parser tests against captured responses (tests/fixtures)
ruff format --check . && ruff check .
```

The cable fixtures (`docOv_ready.json`, `docInfo_6690.json`) are real captures from a synced
6690 Cable on FRITZ!OS 8.25 (CM MAC address blanked).
