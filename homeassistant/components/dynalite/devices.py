"""Devices for the Dynalite integration: one gateway, and one device per area.

Before config entry version 1.2 every entity had its own device, identified by
the entity's unique ID. The migration below moves each area's entities onto one
device, keeping the old device IDs where it can, because automations refer to
devices by ID.
"""

from collections import defaultdict
import re
from typing import Any

from homeassistant.components.automation import (
    DOMAIN as AUTOMATION_DOMAIN,
    automations_with_device,
)
from homeassistant.components.cover import CoverDeviceClass
from homeassistant.components.script import DOMAIN as SCRIPT_DOMAIN, scripts_with_device
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

from .const import (
    CONF_AREA,
    CONF_DEVICE_CLASS,
    CONF_LIGHT,
    CONF_TEMPERATURE,
    CONF_TEMPLATE,
    CONF_TIME_COVER,
    DOMAIN,
    LOGGER,
)

MANUFACTURER = "Dynalite"
MODEL_AREA = "Area"
MODEL_GATEWAY = "Gateway"
ISSUE_ORPHANED_DEVICES = "orphaned_devices"

# Every unique ID from the library starts with this
_UNIQUE_ID_AREA = re.compile(r"^dynalite_area_(\d+)_")
_AREA_IDENTIFIER = re.compile(r"^area_\d+(_temperature)?$")
# Entities that stand for the whole area (and so take the device's name)
_MAIN_ENTITY_SUFFIXES = ("_room_switch", "_time_cover")


def area_from_unique_id(unique_id: str) -> int | None:
    """Return the Dynet area of an entity, from its unique ID."""
    if match := _UNIQUE_ID_AREA.match(unique_id):
        return int(match.group(1))
    return None


# Device identifiers only need to be unique within a config entry
GATEWAY_IDENTIFIER = (DOMAIN, "gateway")


def area_identifier(area: int) -> tuple[str, str]:
    """Return the device identifier of an area."""
    return (DOMAIN, f"area_{area}")


def temperature_identifier(area: int) -> tuple[str, str]:
    """Return the device identifier of an area's temperature sensor."""
    return (DOMAIN, f"area_{area}_temperature")


def area_device_naming(entry: ConfigEntry, area: int, area_name: str) -> dict[str, Any]:
    """Return how an area's device is named, as DeviceInfo fields.

    The name follows what the area is for, from its template: a lighting area
    is "<area> lighting", and a cover area is named after its kind of cover
    ("<area> blind"). Other areas take the area name. Every entity of the
    area must name the device the same way.
    """
    area_config: dict[str, Any] = (entry.data.get(CONF_AREA) or {}).get(str(area)) or {}
    template = area_config.get(CONF_TEMPLATE)
    if template == CONF_LIGHT:
        return {
            "translation_key": "lighting",
            "translation_placeholders": {"area_name": area_name},
        }
    if template == CONF_TIME_COVER:
        # The same fallbacks as the library's: area, template, then shutter
        device_class = (
            area_config.get(CONF_DEVICE_CLASS)
            or (entry.data.get(CONF_TEMPLATE) or {})
            .get(CONF_TIME_COVER, {})
            .get(CONF_DEVICE_CLASS)
            or CoverDeviceClass.SHUTTER
        )
        if device_class not in set(CoverDeviceClass):
            device_class = "cover"
        return {
            "translation_key": f"cover_{device_class}",
            "translation_placeholders": {"area_name": area_name},
        }
    return {"name": area_name}


def entity_name(name: str, area_name: str) -> str | None:
    """Return an entity's name without its area's name.

    None means the entity stands for the whole area and takes the device name.
    """
    if name == area_name:
        return None
    return name.removeprefix(f"{area_name} ") or name


def _is_entity_device(device: dr.AnyDeviceEntry) -> bool:
    """Return if a device is one of the old per-entity devices."""
    return any(
        domain == DOMAIN and area_from_unique_id(value) is not None
        for domain, value in device.identifiers
    )


@callback
def async_get_or_create_gateway(
    hass: HomeAssistant, entry: ConfigEntry
) -> dr.DeviceEntry:
    """Create or update the gateway device."""
    return dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={GATEWAY_IDENTIFIER},
        manufacturer=MANUFACTURER,
        model=MODEL_GATEWAY,
        name=entry.title,
    )


def _area_name(entry: ConfigEntry, area: int) -> str:
    """Return the configured name of an area."""
    area_config: dict[str, Any] = (entry.data.get(CONF_AREA) or {}).get(str(area)) or {}
    return area_config.get(CONF_NAME, f"Area {area}")


@callback
def async_migrate_to_area_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Move every entity from its own device to its area's device.

    An area reuses the old device of its main entity (room switch or cover),
    else of its first entity, so automations using that device keep working
    and its HA area and name carry over. The other entities keep their old
    device's HA area, name, labels and disabled state. Their old devices are
    left empty, for async_remove_orphaned_devices to clean up.
    """
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    gateway = async_get_or_create_gateway(hass, entry)

    entities_by_area: dict[int, list[er.RegistryEntry]] = defaultdict(list)
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if (area := area_from_unique_id(entity.unique_id)) is not None:
            entities_by_area[area].append(entity)

    for area, entities in entities_by_area.items():
        entities.sort(key=lambda entity: entity.unique_id)
        old_devices: dict[str, dr.AnyDeviceEntry] = {}
        for entity in entities:
            if entity.device_id and (device := dev_reg.async_get(entity.device_id)):
                if device.identifiers == {(DOMAIN, entity.unique_id)}:
                    old_devices[entity.entity_id] = device
        area_device, reused_main = _async_area_device(
            dev_reg, entry, area, gateway, entities, old_devices
        )
        device_name = area_device.name_by_user or area_device.name or ""
        for entity in entities:
            changes: dict[str, Any] = {}
            old_device = old_devices.get(entity.entity_id)
            if old_device is not None and entity is not reused_main:
                changes.update(
                    _carry_over(
                        entity,
                        old_device,
                        area_device,
                        device_name,
                        _area_name(entry, area),
                    )
                )
            if entity.device_id != area_device.id:
                changes["device_id"] = area_device.id
            if changes:
                ent_reg.async_update_entity(entity.entity_id, **changes)
    LOGGER.debug("Moved the entities of %s to one device per area", entry.title)


@callback
def _async_area_device(
    dev_reg: dr.DeviceRegistry,
    entry: ConfigEntry,
    area: int,
    gateway: dr.DeviceEntry,
    entities: list[er.RegistryEntry],
    old_devices: dict[str, dr.AnyDeviceEntry],
) -> tuple[dr.AnyDeviceEntry, er.RegistryEntry | None]:
    """Return the area's device, reusing an old one if possible.

    Also returns the main entity whose device was reused: what the user set on
    that device is already on the area device.
    """
    area_info: dict[str, Any] = {
        "model": MODEL_AREA,
        "name": _area_name(entry, area),
        "via_device_id": gateway.id,
    }
    if (reused := _device_to_reuse(entities, old_devices)) is not None:
        entity, device = reused
        is_main = _is_main(entity)
        if not is_main:
            # Its custom name was for that entity (which keeps it), not the area
            area_info["name_by_user"] = None
        updated = dev_reg.async_update_device(
            device.id,
            new_identifiers={area_identifier(area)},
            **area_info,
        )
        assert updated is not None
        return updated, entity if is_main else None
    # A main entity can't have an HA area of its own, so the device takes its
    # old one. Otherwise the device takes the area all old devices shared.
    main_devices = [
        old_devices[entity.entity_id]
        for entity in entities
        if _is_main(entity) and entity.entity_id in old_devices
    ]
    old_areas = {device.area_id for device in main_devices or old_devices.values()}
    common_area = old_areas.pop() if len(old_areas) == 1 else None
    created = dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={area_identifier(area)},
        manufacturer=MANUFACTURER,
        **area_info,
    )
    if common_area:
        updated = dev_reg.async_update_device(created.id, area_id=common_area)
        assert updated is not None
        return updated, None
    return created, None


def _device_to_reuse(
    entities: list[er.RegistryEntry], old_devices: dict[str, dr.AnyDeviceEntry]
) -> tuple[er.RegistryEntry, dr.AnyDeviceEntry] | None:
    """Pick the old device that becomes the area's device, if any."""
    candidates = sorted(
        (entity for entity in entities if entity.entity_id in old_devices),
        key=lambda entity: not _is_main(entity),
    )
    if not candidates:
        return None
    entity = candidates[0]
    device = old_devices[entity.entity_id]
    # A disabled device would disable the area's other entities
    if device.disabled and len(entities) > 1:
        return None
    return entity, device


def _is_main(entity: er.RegistryEntry) -> bool:
    """Return if an entity stands for its whole area."""
    return entity.unique_id.endswith(_MAIN_ENTITY_SUFFIXES)


def _carry_over(
    entity: er.RegistryEntry,
    old_device: dr.AnyDeviceEntry,
    area_device: dr.AnyDeviceEntry,
    device_name: str,
    area_name: str,
) -> dict[str, Any]:
    """Return the entity changes that keep what the user set on its old device."""
    changes: dict[str, Any] = {}
    if not _is_main(entity) and old_device.name:
        # The name the entity gets when it loads. Set now, because an entity
        # needs a name of its own to have an HA area of its own.
        changes["original_name"] = entity_name(old_device.name, area_name)
    has_name = bool(changes.get("original_name") or entity.name)
    if (
        old_device.area_id != area_device.area_id
        and entity.area_id is None
        and has_name
    ):
        changes["area_id"] = old_device.area_id
    if old_device.name_by_user and entity.name is None:
        changes["name"] = (
            entity_name(old_device.name_by_user, device_name) or old_device.name_by_user
        )
    if old_device.labels - entity.labels:
        changes["labels"] = entity.labels | old_device.labels
    if old_device.disabled and entity.disabled_by is er.RegistryEntryDisabler.DEVICE:
        changes["disabled_by"] = er.RegistryEntryDisabler.USER
    return changes


@callback
def async_remove_orphaned_devices(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove old per-entity devices that are empty and not used anywhere.

    Ones still used by automations or scripts are kept, so those keep working,
    and listed in a repair issue. Run once automations and scripts are loaded.
    """
    dev_reg = dr.async_get(hass)
    ent_reg = er.async_get(hass)
    in_use: list[str] = []
    for device in dr.async_entries_for_config_entry(dev_reg, entry.entry_id):
        if not _is_entity_device(device) or er.async_entries_for_device(
            ent_reg, device.id, include_disabled_entities=True
        ):
            continue
        users = [
            f"[{_entity_name(hass, entity_id)}](/config/{domain}/edit/"
            f"{_edit_id(hass, entity_id)})"
            for domain, entity_ids in (
                (AUTOMATION_DOMAIN, automations_with_device(hass, device.id)),
                (SCRIPT_DOMAIN, scripts_with_device(hass, device.id)),
            )
            for entity_id in entity_ids
        ]
        if users:
            in_use.append(f"- {device.name_by_user or device.name}: {', '.join(users)}")
            continue
        LOGGER.debug("Removing unused device %s", device.name)
        dev_reg.async_remove_device(device.id)

    if not in_use:
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ORPHANED_DEVICES)
        return
    ir.async_create_issue(
        hass,
        DOMAIN,
        ISSUE_ORPHANED_DEVICES,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=ISSUE_ORPHANED_DEVICES,
        translation_placeholders={"items": "\n".join(in_use)},
    )


def _entity_name(hass: HomeAssistant, entity_id: str) -> str:
    """Return the name of an automation or script."""
    if state := hass.states.get(entity_id):
        return state.name
    return entity_id


def _edit_id(hass: HomeAssistant, entity_id: str) -> str:
    """Return the ID the automation or script editor uses."""
    if entry := er.async_get(hass).async_get(entity_id):
        return entry.unique_id
    return entity_id.split(".", 1)[1]


def is_removable_device(entry: ConfigEntry, device: dr.AnyDeviceEntry) -> bool:
    """Return if the user may delete a device.

    Old per-entity devices may go, and so may areas that are no longer
    configured. The gateway and configured areas may not.
    """
    if _is_entity_device(device):
        return True
    current: set[tuple[str, str]] = set()
    for key, area_config in (entry.data.get(CONF_AREA) or {}).items():
        # Keys can be padded ("012")
        if str(key).isdecimal():
            current.add(area_identifier(int(key)))
            if (area_config or {}).get(CONF_TEMPERATURE):
                current.add(temperature_identifier(int(key)))
    return all(
        domain == DOMAIN and _AREA_IDENTIFIER.match(value)
        for domain, value in device.identifiers
    ) and not (device.identifiers & current)
