"""Support for the Dynalite networks."""

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import AnyDeviceEntry
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.typing import ConfigType

from .bridge import DynaliteBridge
from .const import DEFAULT_PORT, DOMAIN, LOGGER, PLATFORMS
from .convert_config import convert_config
from .devices import (
    async_get_or_create_gateway,
    async_migrate_to_area_devices,
    async_remove_orphaned_devices,
    is_removable_device,
)
from .panel import async_register_dynalite_frontend
from .services import async_setup_services

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type DynaliteConfigEntry = ConfigEntry[DynaliteBridge]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up the Dynalite platform."""
    async_setup_services(hass)

    await async_register_dynalite_frontend(hass)

    return True


async def async_entry_changed(hass: HomeAssistant, entry: DynaliteConfigEntry) -> None:
    """Reload entry since the data has changed."""
    bridge = entry.runtime_data
    if (entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT)) != (
        bridge.host,
        bridge.port,
    ):
        # The library can't move its connection, so set up the entry again
        LOGGER.debug("Reloading entry %s for a new gateway address", entry.data)
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return
    removed = bridge.config_at_device_removal
    if removed is not None and removed != entry.data:
        # The library never re-adds a device it already created, so a removed
        # device only comes back after a full reload.
        LOGGER.debug("Reloading entry %s after a device removal", entry.data)
        hass.config_entries.async_schedule_reload(entry.entry_id)
        return
    LOGGER.debug("Reconfiguring entry %s", entry.data)
    bridge.reload_config(entry.data)
    LOGGER.debug("Reconfiguring entry finished %s", entry.data)


async def async_migrate_entry(hass: HomeAssistant, entry: DynaliteConfigEntry) -> None:
    """Migrate an old config entry (Home Assistant rejects newer major versions)."""
    if entry.version == 1 and entry.minor_version < 2:
        # 1.2: one device per area instead of one per entity
        async_migrate_to_area_devices(hass, entry)
        hass.config_entries.async_update_entry(entry, minor_version=2)


async def async_setup_entry(hass: HomeAssistant, entry: DynaliteConfigEntry) -> None:
    """Set up a bridge from a config entry."""
    LOGGER.debug("Setting up entry %s", entry.data)
    bridge = DynaliteBridge(hass, convert_config(entry.data))

    if not await bridge.async_setup():
        raise ConfigEntryNotReady(f"Could not set up bridge at {bridge.host}")

    entry.runtime_data = bridge
    entry.async_on_unload(bridge.async_reset)
    entry.async_on_unload(entry.add_update_listener(async_entry_changed))
    async_get_or_create_gateway(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def remove_orphaned_devices(hass: HomeAssistant) -> None:
        async_remove_orphaned_devices(hass, entry)

    # Automations and scripts must be loaded to tell which devices they use
    entry.async_on_unload(async_at_started(hass, remove_orphaned_devices))


async def async_unload_entry(hass: HomeAssistant, entry: DynaliteConfigEntry) -> None:
    """Unload a config entry."""
    LOGGER.debug("Unloading entry %s", entry.data)
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: DynaliteConfigEntry, device_entry: AnyDeviceEntry
) -> bool:
    """Allow deleting old per-entity devices and areas no longer configured."""
    if entry.state is not ConfigEntryState.LOADED:
        return False
    if not is_removable_device(entry, device_entry):
        return False
    entry.runtime_data.config_at_device_removal = entry.data
    return True
