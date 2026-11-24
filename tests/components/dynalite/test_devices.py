"""Test Dynalite devices: one per area, and the migration from one per entity."""

from unittest.mock import AsyncMock, Mock, patch

from dynalite_devices_lib.cover import DynaliteTimeCoverWithTiltDevice
from dynalite_devices_lib.light import DynaliteChannelLightDevice
from dynalite_devices_lib.switch import (
    DynaliteDualPresetSwitchDevice,
    DynalitePresetSwitchDevice,
)
import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components import dynalite
from homeassistant.components.dynalite.devices import ISSUE_ORPHANED_DEVICES
from homeassistant.const import ATTR_FRIENDLY_NAME, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
    label_registry as lr,
)
from homeassistant.setup import async_setup_component

DOMAIN = dynalite.DOMAIN
HOST = "1.2.3.4"


def mock_device(spec, category, unique_id, name, area_name):
    """Create a library device as the library names it."""
    device = Mock(spec=spec)
    device.category = category
    device.unique_id = unique_id
    device.name = name
    device.area_name = area_name
    device.is_on = False
    device.brightness = 0
    return device


def config_entry(minor_version=2, areas=None) -> MockConfigEntry:
    """Create a Dynalite config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=HOST,
        data={CONF_HOST: HOST, "area": areas or {}},
        version=1,
        minor_version=minor_version,
    )


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry, devices) -> None:
    """Set up an entry whose library reports these devices."""
    entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.dynalite.bridge.DynaliteDevices"
    ) as mock_dyn_dev:
        mock_dyn_dev().async_setup = AsyncMock(return_value=True)
        mock_dyn_dev.return_value.async_reset = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        mock_dyn_dev.mock_calls[1][2]["new_device_func"](devices)
    await hass.async_block_till_done()


def area_device(
    device_registry: dr.DeviceRegistry, entry: MockConfigEntry, area: int
) -> dr.DeviceEntry:
    """Return the device of an area."""
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"area_{area}"), entry.entry_id
    )
    assert device is not None
    return device


async def test_one_device_per_area(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test an area's entities share a device, under the gateway device."""
    entry = config_entry()
    await setup_entry(
        hass,
        entry,
        [
            mock_device(
                DynaliteDualPresetSwitchDevice,
                "switch",
                "dynalite_area_12_room_switch",
                "Kids room",
                "Kids room",
            ),
            mock_device(
                DynaliteChannelLightDevice,
                "light",
                "dynalite_area_12_channel_3",
                "Kids room Channel 3",
                "Kids room",
            ),
            mock_device(
                DynalitePresetSwitchDevice,
                "switch",
                "dynalite_area_93_preset_1",
                "Rumpus TV Set volume",
                "Rumpus TV",
            ),
        ],
    )
    gateway = device_registry.async_get_device_by_identifier(
        (DOMAIN, "gateway"), entry.entry_id
    )
    assert gateway is not None
    assert gateway.name == HOST
    assert gateway.model == "Gateway"
    kids_room = area_device(device_registry, entry, 12)
    assert kids_room.name == "Kids room"
    assert kids_room.model == "Area"
    assert kids_room.manufacturer == "Dynalite"
    assert kids_room.via_device_id == gateway.id
    assert area_device(device_registry, entry, 93).name == "Rumpus TV"

    # The room switch is the device's main entity; the others name their part
    room_switch = entity_registry.async_get("switch.kids_room")
    assert room_switch.device_id == kids_room.id
    assert room_switch.original_name is None
    assert hass.states.get("switch.kids_room").attributes[ATTR_FRIENDLY_NAME] == (
        "Kids room"
    )
    channel = entity_registry.async_get("light.kids_room_channel_3")
    assert channel.device_id == kids_room.id
    assert channel.original_name == "Channel 3"
    assert entity_registry.async_get("switch.rumpus_tv_set_volume").original_name == (
        "Set volume"
    )


async def old_layout(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    area_registry: ar.AreaRegistry,
    entry: MockConfigEntry,
) -> dict[str, er.RegistryEntry]:
    """Register entities the way versions before 1.2 did: one device each."""
    entry.add_to_hass(hass)
    area_registry.async_create("Kids bed")
    area_registry.async_create("Plant room")
    area_registry.async_create("Yard")
    entities = {}

    def old(platform, unique_id, name, **device_changes):
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, unique_id)},
            manufacturer="Dynalite",
            name=name,
        )
        if device_changes:
            device_registry.async_update_device(device.id, **device_changes)
        entity = entity_registry.async_get_or_create(
            platform,
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id,
            has_entity_name=True,
            original_name=None,
            disabled_by=(
                er.RegistryEntryDisabler.DEVICE
                if device_changes.get("disabled_by")
                else None
            ),
        )
        entities[unique_id] = entity

    # Kids room: its presets' devices are in an HA area, its room switch's isn't
    old("switch", "dynalite_area_12_room_switch", "Kids room")
    old("switch", "dynalite_area_12_preset_1", "Kids room On", area_id="kids_bed")
    old(
        "switch",
        "dynalite_area_12_preset_4",
        "Kids room Off",
        area_id="kids_bed",
        labels={"bedtime"},
    )
    # Plant room: the room switch's device was renamed and put in an HA area
    old(
        "switch",
        "dynalite_area_23_room_switch",
        "Plant room",
        name_by_user="Lights",
        area_id="plant_room",
    )
    # Carport: a disabled device with only one entity
    old(
        "switch",
        "dynalite_area_29_room_switch",
        "Carport",
        disabled_by=dr.DeviceEntryDisabler.USER,
    )
    # Garage: a disabled room switch device, and an enabled channel
    old(
        "switch",
        "dynalite_area_40_room_switch",
        "Garage",
        disabled_by=dr.DeviceEntryDisabler.USER,
    )
    old("light", "dynalite_area_40_channel_1", "Garage Channel 1", area_id="yard")
    # Shed: like Garage, but in an HA area that the new device takes over
    old(
        "switch",
        "dynalite_area_41_room_switch",
        "Shed",
        disabled_by=dr.DeviceEntryDisabler.USER,
        area_id="plant_room",
    )
    old("light", "dynalite_area_41_channel_1", "Shed Channel 1", area_id="yard")
    # An entity whose device is gone
    entities["dynalite_area_60_channel_1"] = entity_registry.async_get_or_create(
        "light",
        DOMAIN,
        "dynalite_area_60_channel_1",
        config_entry=entry,
        has_entity_name=True,
    )
    # Rumpus TV volume: no room switch; the first preset's device was renamed
    old(
        "switch",
        "dynalite_area_93_preset_1",
        "Rumpus TV set volume Set volume",
        name_by_user="Volume up",
    )
    old("switch", "dynalite_area_93_preset_4", "Rumpus TV set volume Null")
    # Gate: no room switch, all in the same HA area
    old("switch", "dynalite_area_150_preset_1", "Gate Open", area_id="yard")
    old("switch", "dynalite_area_150_preset_4", "Gate Close", area_id="yard")
    return entities


@pytest.mark.parametrize("minor_version", [1])
async def test_migration(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    area_registry: ar.AreaRegistry,
    issue_registry: ir.IssueRegistry,
    label_registry: lr.LabelRegistry,
    minor_version: int,
) -> None:
    """Test moving from one device per entity to one per area."""
    label_registry.async_create("bedtime")
    entry = config_entry(
        minor_version,
        areas={
            "12": {"name": "Kids room"},
            "23": {"name": "Plant room"},
            "29": {"name": "Carport"},
            "40": {"name": "Garage"},
            "93": {"name": "Rumpus TV set volume"},
        },
    )
    old = await old_layout(hass, device_registry, entity_registry, area_registry, entry)
    old_device_ids = {unique_id: entity.device_id for unique_id, entity in old.items()}

    def migrated(unique_id: str) -> er.RegistryEntry:
        return entity_registry.async_get(old[unique_id].entity_id)

    def used_by_automation(hass: HomeAssistant, device_id: str) -> list[str]:
        if device_id == old_device_ids["dynalite_area_12_preset_1"]:
            return ["automation.kids_bedtime", "automation.not_registered"]
        return []

    entity_registry.async_get_or_create(
        "automation", "automation", "1700000000", suggested_object_id="kids_bedtime"
    )
    hass.states.async_set(
        "automation.kids_bedtime", "on", {ATTR_FRIENDLY_NAME: "Kids bedtime"}
    )

    await async_setup_component(hass, "automation", {})
    await async_setup_component(hass, "script", {})
    with patch(
        "homeassistant.components.dynalite.devices.automations_with_device",
        side_effect=used_by_automation,
    ):
        await setup_entry(hass, entry, [])
    assert entry.minor_version == 2
    gateway = device_registry.async_get_device_by_identifier(
        (DOMAIN, "gateway"), entry.entry_id
    )

    # Kids room reuses the room switch's device, and the presets keep their area
    kids_room = area_device(device_registry, entry, 12)
    assert kids_room.id == old_device_ids["dynalite_area_12_room_switch"]
    assert kids_room.via_device_id == gateway.id
    assert kids_room.model == "Area"
    assert kids_room.area_id is None
    for unique_id in ("dynalite_area_12_preset_1", "dynalite_area_12_preset_4"):
        assert migrated(unique_id).device_id == kids_room.id
        assert migrated(unique_id).area_id == "kids_bed"
    assert migrated("dynalite_area_12_preset_4").labels == {"bedtime"}
    assert migrated("dynalite_area_12_room_switch").area_id is None

    # Plant room's device keeps its custom name and HA area
    plant_room = area_device(device_registry, entry, 23)
    assert plant_room.id == old_device_ids["dynalite_area_23_room_switch"]
    assert plant_room.name_by_user == "Lights"
    assert plant_room.area_id == "plant_room"
    assert migrated("dynalite_area_23_room_switch").name is None

    # Carport's device stays disabled, with its entity
    carport = area_device(device_registry, entry, 29)
    assert carport.id == old_device_ids["dynalite_area_29_room_switch"]
    assert carport.disabled
    assert (
        migrated("dynalite_area_29_room_switch").disabled_by
        is er.RegistryEntryDisabler.DEVICE
    )

    # Garage gets a new device, so the enabled channel isn't disabled
    garage = area_device(device_registry, entry, 40)
    assert garage.id not in old_device_ids.values()
    assert not garage.disabled
    assert garage.area_id is None
    assert garage.name == "Garage"
    room_switch = migrated("dynalite_area_40_room_switch")
    assert room_switch.device_id == garage.id
    assert room_switch.disabled_by is er.RegistryEntryDisabler.USER
    channel = migrated("dynalite_area_40_channel_1")
    assert channel.device_id == garage.id
    assert channel.disabled_by is None
    assert channel.area_id == "yard"

    shed = area_device(device_registry, entry, 41)
    assert shed.area_id == "plant_room"
    assert migrated("dynalite_area_41_room_switch").area_id is None
    assert migrated("dynalite_area_41_channel_1").area_id == "yard"
    assert migrated("dynalite_area_60_channel_1").device_id == (
        area_device(device_registry, entry, 60).id
    )

    # Without a room switch the first entity's device is reused; its custom
    # name stays with that entity
    volume = area_device(device_registry, entry, 93)
    assert volume.id == old_device_ids["dynalite_area_93_preset_1"]
    assert volume.name == "Rumpus TV set volume"
    assert volume.name_by_user is None
    assert migrated("dynalite_area_93_preset_1").name == "Volume up"
    assert migrated("dynalite_area_93_preset_4").device_id == volume.id

    # An area missing from the config is still named
    gate = area_device(device_registry, entry, 150)
    assert gate.name == "Area 150"
    assert gate.area_id == "yard"
    assert migrated("dynalite_area_150_preset_4").area_id is None

    # Empty old devices are removed, except the one an automation uses
    remaining = {
        device.id
        for device in dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    }
    for unique_id in (
        "dynalite_area_12_preset_4",
        "dynalite_area_40_room_switch",
        "dynalite_area_40_channel_1",
        "dynalite_area_93_preset_4",
        "dynalite_area_150_preset_4",
    ):
        assert old_device_ids[unique_id] not in remaining
    assert old_device_ids["dynalite_area_12_preset_1"] in remaining
    issue = issue_registry.async_get_issue(DOMAIN, ISSUE_ORPHANED_DEVICES)
    assert issue is not None
    assert issue.translation_placeholders == {
        "items": "- Kids room On: [Kids bedtime](/config/automation/edit/1700000000),"
        " [automation.not_registered](/config/automation/edit/not_registered)"
    }

    # Once nothing uses it, it goes at the next start and so does the issue
    with patch(
        "homeassistant.components.dynalite.bridge.DynaliteDevices"
    ) as mock_dyn_dev:
        mock_dyn_dev().async_setup = AsyncMock(return_value=True)
        mock_dyn_dev.return_value.async_reset = AsyncMock()
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
    assert device_registry.async_get(old_device_ids["dynalite_area_12_preset_1"]) is (
        None
    )
    assert issue_registry.async_get_issue(DOMAIN, ISSUE_ORPHANED_DEVICES) is None


async def test_remove_device(
    hass: HomeAssistant, device_registry: dr.DeviceRegistry
) -> None:
    """Test which devices the user may delete."""
    entry = config_entry(
        areas={"12": {"name": "Kids room", "temperature": "passive"}, "13": {}}
    )
    await setup_entry(hass, entry, [])

    def device(identifier: str) -> dr.DeviceEntry:
        return device_registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, identifier)}
        )

    removable = dynalite.async_remove_config_entry_device
    assert not await removable(hass, entry, device("gateway"))
    assert not await removable(hass, entry, device("area_12"))
    assert not await removable(hass, entry, device("area_12_temperature"))
    assert await removable(hass, entry, device("area_13_temperature"))
    assert await removable(hass, entry, device("area_14"))
    assert await removable(hass, entry, device("dynalite_area_12_preset_1"))


@pytest.mark.parametrize(
    ("area_config", "template_config", "device_name"),
    [
        ({"class": "blind"}, {}, "Kids room blind"),
        ({}, {"time_cover": {"class": "curtain"}}, "Kids room curtain"),
        ({}, {}, "Kids room shutter"),
        ({"class": "porthole"}, {}, "Kids room cover"),
    ],
)
async def test_cover_device_name(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    area_config: dict,
    template_config: dict,
    device_name: str,
) -> None:
    """Test a cover area's device is named after its kind of cover."""
    entry = config_entry(
        areas={"12": {"name": "Kids room", "template": "time_cover", **area_config}}
    )
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "template": template_config}
    )
    cover = mock_device(
        DynaliteTimeCoverWithTiltDevice,
        "cover",
        "dynalite_area_12_time_cover",
        "Kids room",
        "Kids room",
    )
    cover.device_class = "blind"
    cover.current_cover_position = 0
    cover.current_cover_tilt_position = 0
    cover.is_opening = cover.is_closing = False
    cover.is_closed = True
    await setup_entry(hass, entry, [cover])
    assert area_device(device_registry, entry, 12).name == device_name
    # The cover is the device's main entity, so it shows the device's name
    [entity] = er.async_entries_for_device(
        er.async_get(hass), area_device(device_registry, entry, 12).id
    )
    assert hass.states.get(entity.entity_id).name == device_name
