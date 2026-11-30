"""FRITZ!Box Line Monitor: DOCSIS/DSL line details, failover and traffic from the web UI."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FritzAuthError, FritzError, FritzWebClient
from .const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME, CONF_VERIFY_SSL
from .coordinator import FritzLineCoordinator

type FritzLineConfigEntry = ConfigEntry[FritzLineCoordinator]

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]


def create_client(hass: HomeAssistant, data: dict[str, object]) -> FritzWebClient:
    """Build a client on HA's shared session (boxes use a self-signed certificate)."""
    return FritzWebClient(
        async_get_clientsession(hass, verify_ssl=bool(data.get(CONF_VERIFY_SSL, False))),
        str(data[CONF_HOST]),
        str(data[CONF_USERNAME]),
        str(data[CONF_PASSWORD]),
    )


async def async_setup_entry(hass: HomeAssistant, entry: FritzLineConfigEntry) -> bool:
    client = create_client(hass, dict(entry.data))
    try:
        box_info = await client.async_box_info()
        await client.async_login()
    except FritzAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except FritzError as err:
        raise ConfigEntryNotReady(str(err)) from err

    coordinator = FritzLineCoordinator(hass, entry, client, box_info)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(client.async_logout)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: FritzLineConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: FritzLineConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
