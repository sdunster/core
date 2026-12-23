"""Devices for the Dynalite integration.

A config entry is one Dynet network, shown as a service device. Each Dynet area
is a child device of it, and holds the area's entities. A panel is a device of its
own, linked to the network, because it is a separate thing on the wall.
"""

from typing import Any

from homeassistant.components.automation import automations_with_device
from homeassistant.components.script import scripts_with_device
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import (
    CONF_AREA,
    CONF_DEVICE_CODE,
    CONF_PANEL,
    CONF_TEMPERATURE,
    DEFAULT_PANEL_DEVICE_CODE,
    DOMAIN,
    LOGGER,
)

# Device identifiers only need to be unique within a config entry
NETWORK_IDENTIFIER = (DOMAIN, "network")


def area_identifier(area: int) -> tuple[str, str]:
    """Return the device identifier of a Dynet area."""
    return (DOMAIN, f"area_{area}")


def panel_identifier(device_code: int, box: int) -> tuple[str, str]:
    """Return the device identifier of a panel."""
    return (DOMAIN, f"device_{device_code:02x}_{box}")


def panel_names(entry: ConfigEntry) -> dict[tuple[str, str], str]:
    """Return the names of the configured panels, by device identifier."""
    temperature = entry.data.get(CONF_TEMPERATURE) or {}
    default_code = temperature.get(CONF_DEVICE_CODE, DEFAULT_PANEL_DEVICE_CODE)
    panels = temperature.get(CONF_PANEL) or {}
    # Panels without settings can be stored as a list of box numbers
    configs = panels if isinstance(panels, dict) else dict.fromkeys(panels)
    return {
        panel_identifier(
            (config or {}).get(CONF_DEVICE_CODE, default_code), int(box)
        ): (config or {}).get(CONF_NAME, f"Panel {int(box)}")
        for box, config in configs.items()
    }


def area_configs(entry: ConfigEntry) -> dict[int, dict[str, Any]]:
    """Return the settings of the configured areas, by area number.

    Keys can be zero-padded, and an area without settings can be stored as None.
    """
    return {
        int(area): config or {}
        for area, config in (entry.data.get(CONF_AREA) or {}).items()
        if str(area).isdecimal()
    }


@callback
def async_create_network_device(
    hass: HomeAssistant, entry: ConfigEntry
) -> dr.DeviceEntry:
    """Create or update the device of the network."""
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        entry_type=dr.DeviceEntryType.SERVICE,
        identifiers={NETWORK_IDENTIFIER},
        manufacturer="Dynalite",
        name=entry.title,
    )


@callback
def async_update_device_names(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Rename the devices of areas and panels with another name in the config.

    Home Assistant only takes a device's name from its entities when they are
    added. A name that the user gave the device stays.
    """
    dev_reg = dr.async_get(hass)
    for area, config in area_configs(entry).items():
        device = dev_reg.async_get_child_device_by_identifier(
            area_identifier(area), entry.entry_id
        )
        name = config.get(CONF_NAME, f"Area {area}")
        if device and device.name != name:
            dev_reg.async_update_child_device(device.id, name=name)
    for identifier, name in panel_names(entry).items():
        panel = dev_reg.async_get_device_by_identifier(identifier, entry.entry_id)
        if panel and panel.name != name:
            dev_reg.async_update_device(panel.id, name=name)


def is_removable_device(entry: ConfigEntry, device: dr.AnyDeviceEntry) -> bool:
    """Return if the user may delete a device.

    That is an area or panel that is no longer configured, or a device left over
    from the migration to one device per area.
    """
    if isinstance(device, dr.ChildDeviceEntry):
        return not any(
            area_identifier(area) in device.identifiers for area in area_configs(entry)
        )
    return not device.identifiers & {NETWORK_IDENTIFIER, *panel_names(entry)}


@callback
def async_remove_leftover_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove devices that the migration to one device per area left empty.

    Ones that an automation or script uses are kept until the user deletes them,
    so the user can see what the automation was for. This can only run once
    automations and scripts are loaded.
    """
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if (
            NETWORK_IDENTIFIER in device.identifiers
            or er.async_entries_for_device(
                ent_reg, device.id, include_disabled_entities=True
            )
            or automations_with_device(hass, device.id)
            or scripts_with_device(hass, device.id)
        ):
            continue
        LOGGER.debug("Removing unused device %s", device.name)
        dev_reg.async_remove_device(device.id)
