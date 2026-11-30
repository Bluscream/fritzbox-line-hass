"""Constants for the FRITZ!Box Line Monitor integration."""

from __future__ import annotations

DOMAIN = "fritzbox_line"
DEFAULT_HOST = "https://192.168.178.1"
DEFAULT_SCAN_INTERVAL = 120  # seconds; the web UI is slow, five requests per refresh
MIN_SCAN_INTERVAL = 30

CONF_HOST = "host"
CONF_USERNAME = "username"
CONF_PASSWORD = "password"  # noqa: S105 -- config-entry key, not a credential.
CONF_VERIFY_SSL = "verify_ssl"
CONF_SCAN_INTERVAL = "scan_interval"

EVENT_ACTIVE_CONNECTION_CHANGED = f"{DOMAIN}_active_connection_changed"
EVENT_LINE_STATE_CHANGED = f"{DOMAIN}_line_state_changed"
