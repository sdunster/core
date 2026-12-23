"""Test the migration to one device per Dynalite area."""

from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant.common import MockConfigEntry

from homeassistant.components.dynalite.const import DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    label_registry as lr,
)

ROOM = {"template": "room", "room_on": "1", "room_off": "4", "nodefault": True}
ON_OFF = {"1": {"name": "On"}, "4": {"name": "Off"}}
AREAS = {
    # An on/off area, whose presets are not entities, and a channel
    "12": {"name": "Kids room", **ROOM, "channel": {"3": {"name": "Downlights"}}},
    "23": {"name": "Plant room", **ROOM},
    "29": {"name": "Carport", **ROOM},
    "040": {"name": "Garage", **ROOM, "channel": {"1": {}}},
    "93": {
        "name": "TV volume",
        "nodefault": True,
        "preset": {"1": {"name": "Set"}, "4": {"name": "Null"}},
    },
    "150": {"name": "Gate", "nodefault": True, "preset": ON_OFF},
}


@pytest.fixture(autouse=True)
def mock_connection():
    """Use the library without a gateway."""
    with patch(
        "homeassistant.components.dynalite.bridge.DynaliteDevices.async_setup",
        return_value=True,
    ):
        yield


@pytest.fixture(autouse=True)
def areas_and_labels(
    area_registry: ar.AreaRegistry, label_registry: lr.LabelRegistry
) -> None:
    """Create the Home Assistant areas and labels that devices use."""
    for name in ("Bedroom", "Conservatory", "Yard"):
        area_registry.async_create(name)
    label_registry.async_create("bedtime")


def create_entry(hass: HomeAssistant, minor_version: int) -> MockConfigEntry:
    """Create a config entry from before the migration."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id="network1",
        title="Dynet",
        version=1,
        minor_version=minor_version,
        data={CONF_HOST: "1.2.3.4", "area": AREAS},
    )
    entry.add_to_hass(hass)
    return entry


class OldLayout:
    """Registers entities with a device each, as version 1.1 did."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        """Initialize the layout."""
        self.dev_reg = dr.async_get(hass)
        self.ent_reg = er.async_get(hass)
        self.entry = entry
        self.device_ids: dict[str, str] = {}
        self.entity_ids: dict[str, str] = {}

    def add(self, platform: str, item: str, name: str, **device_changes: Any) -> None:
        """Register an entity and its device."""
        unique_id = f"dynalite_{item}"
        device = self.dev_reg.async_get_or_create(
            config_entry_id=self.entry.entry_id,
            identifiers={(DOMAIN, unique_id)},
            manufacturer="Dynalite",
            name=name,
        )
        self.dev_reg.async_update_device(device.id, **device_changes)
        self.device_ids[item] = device.id
        self.add_entity(platform, item, None, device.id)

    def add_entity(
        self, platform: str, item: str, name: str | None, device_id: str | None
    ) -> None:
        """Register an entity."""
        disabled = device_id and self.dev_reg.async_get(device_id).disabled
        self.entity_ids[item] = self.ent_reg.async_get_or_create(
            platform,
            DOMAIN,
            f"dynalite_{item}",
            config_entry=self.entry,
            device_id=device_id,
            has_entity_name=True,
            original_name=name,
            suggested_object_id=f"old_{item}",
            disabled_by=er.RegistryEntryDisabler.DEVICE if disabled else None,
        ).entity_id

    def entity(self, item: str) -> er.RegistryEntry:
        """Return the current entry of an entity, which kept its entity ID."""
        entity = self.ent_reg.async_get(self.entity_ids[item])
        assert entity
        assert entity.unique_id == f"network1_{item}"
        return entity

    def area_device(self, area: int) -> dr.ChildDeviceEntry:
        """Return the device of an area, which is part of the network device."""
        network = self.dev_reg.async_get_device_by_identifier(
            (DOMAIN, "network"), self.entry.entry_id
        )
        assert network
        assert network.name == "Dynet"
        assert network.entry_type is dr.DeviceEntryType.SERVICE
        device = self.dev_reg.async_get_child_device_by_identifier(
            (DOMAIN, f"area_{area}"), self.entry.entry_id
        )
        assert device
        assert device.identifiers == {(DOMAIN, f"area_{area}")}
        assert device.parent_device_id == network.id
        return device


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the entry like after a restart, which migrates it."""
    dr.async_get(hass).async_config_entry_unloaded(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert (entry.version, entry.minor_version) == (2, 1)


async def test_room_switch_device_is_reused(hass: HomeAssistant) -> None:
    """Test an area takes over the device of its room switch."""
    old = OldLayout(hass, create_entry(hass, 1))
    old.add("switch", "area_12_room_switch", "Kids room")
    old.add(
        "light",
        "area_12_channel_3",
        "Kids room Downlights",
        area_id="bedroom",
        labels={"bedtime"},
        name_by_user="Kids room Stars",
    )
    old.add(
        "switch",
        "area_23_room_switch",
        "Plant room",
        name_by_user="Plants",
        area_id="conservatory",
    )
    entity_count = len(old.ent_reg.entities)
    await setup_entry(hass, old.entry)
    # Every entity was found again, so none was added twice
    assert {
        entity.entity_id
        for entity in er.async_entries_for_config_entry(old.ent_reg, "network1")
    } >= set(old.entity_ids.values())
    assert entity_count == 3
    assert hass.states.get("light.old_area_12_channel_3")

    kids_room = old.area_device(12)
    assert kids_room.id == old.device_ids["area_12_room_switch"]
    assert kids_room.name == "Kids room"
    assert kids_room.area_id is None
    assert old.entity("area_12_room_switch").device_id == kids_room.id
    # What the user set on the channel's device moved to the channel
    channel = old.entity("area_12_channel_3")
    assert channel.device_id == kids_room.id
    assert channel.area_id == "bedroom"
    assert channel.labels == {"bedtime"}
    assert channel.name == "Stars"
    assert channel.original_name == "Downlights"

    plant_room = old.area_device(23)
    assert plant_room.id == old.device_ids["area_23_room_switch"]
    assert plant_room.name_by_user == "Plants"
    assert plant_room.area_id == "conservatory"
    assert old.entity("area_23_room_switch").name is None


async def test_area_without_room_switch(hass: HomeAssistant) -> None:
    """Test an area takes over the device of its first entity."""
    old = OldLayout(hass, create_entry(hass, 1))
    old.add("switch", "area_93_preset_1", "TV volume Set", name_by_user="Volume up")
    old.add("switch", "area_93_preset_4", "TV volume Null")
    old.add("switch", "area_150_preset_1", "Gate On", area_id="yard")
    old.add("switch", "area_150_preset_4", "Gate Off", area_id="yard")
    # An area that was found on the bus, and is not in the config
    old.add("light", "area_7_channel_1", "Area 7 Channel 1")
    await setup_entry(hass, old.entry)

    volume = old.area_device(93)
    assert volume.id == old.device_ids["area_93_preset_1"]
    assert volume.name == "TV volume"
    # The custom name was for the preset, not for the area
    assert volume.name_by_user is None
    assert old.entity("area_93_preset_1").name == "Volume up"
    assert old.entity("area_93_preset_4").device_id == volume.id

    assert old.area_device(150).area_id == "yard"
    assert old.entity("area_150_preset_4").area_id is None

    assert old.area_device(7).name == "Area 7"
    assert old.entity("area_7_channel_1").original_name == "Channel 1"


async def test_disabled_devices(hass: HomeAssistant) -> None:
    """Test a disabled device does not disable the rest of its area."""
    old = OldLayout(hass, create_entry(hass, 1))
    disabled = dr.DeviceEntryDisabler.USER
    old.add("switch", "area_29_room_switch", "Carport", disabled_by=disabled)
    old.add(
        "switch",
        "area_40_room_switch",
        "Garage",
        disabled_by=disabled,
        area_id="yard",
    )
    old.add("light", "area_40_channel_1", "Garage Channel 1", area_id="bedroom")
    await setup_entry(hass, old.entry)

    # The only entity of its area, so all of it stays disabled
    carport = old.area_device(29)
    assert carport.id == old.device_ids["area_29_room_switch"]
    assert carport.disabled
    assert (
        old.entity("area_29_room_switch").disabled_by is er.RegistryEntryDisabler.DEVICE
    )

    garage = old.area_device(40)
    assert garage.id not in old.device_ids.values()
    assert not garage.disabled
    assert garage.area_id == "yard"
    assert (
        old.entity("area_40_room_switch").disabled_by is er.RegistryEntryDisabler.USER
    )
    channel = old.entity("area_40_channel_1")
    assert channel.disabled_by is None
    assert channel.area_id == "bedroom"


async def test_entity_without_device(hass: HomeAssistant) -> None:
    """Test an entity whose device is gone gets its area's device."""
    old = OldLayout(hass, create_entry(hass, 1))
    old.add_entity("switch", "area_23_room_switch", None, None)
    await setup_entry(hass, old.entry)
    assert old.entity("area_23_room_switch").device_id == old.area_device(23).id


@pytest.mark.parametrize("interrupted", [False, True])
async def test_area_devices_of_version_1_2(
    hass: HomeAssistant, interrupted: bool
) -> None:
    """Test development versions, with area devices linked to a gateway device."""
    entry = create_entry(hass, 2)
    old = OldLayout(hass, entry)
    gateway = old.dev_reg.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway")},
        manufacturer="Dynalite",
        model="Gateway",
        name="Dynet",
    )

    def add_device(identifier: str, name: str, **changes: Any) -> dr.DeviceEntry:
        device = old.dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, identifier)},
            name=name,
            via_device_id=gateway.id,
        )
        return old.dev_reg.async_update_device(device.id, **changes)

    kids_room = add_device(
        "area_12", "Kids room lighting", name_by_user="Den", area_id="bedroom"
    )
    old.add_entity("switch", "area_12_room_switch", None, kids_room.id)
    old.add_entity("light", "area_12_channel_3", "Downlights", kids_room.id)
    temperature = add_device("area_12_temperature", "Kids room temperature")
    old.add_entity("sensor", "area_12_temperature", None, temperature.id)

    if interrupted:
        with (
            patch(
                "homeassistant.components.dynalite.migration._carry_over",
                side_effect=RuntimeError,
            ),
        ):
            assert not await hass.config_entries.async_setup(entry.entry_id)
        assert entry.version == 1
        entry.mock_state(hass, ConfigEntryState.NOT_LOADED)
    await setup_entry(hass, entry)

    area_device = old.area_device(12)
    assert area_device.id == kids_room.id
    assert area_device.parent_device_id == gateway.id
    assert area_device.name == "Kids room"
    assert area_device.name_by_user == "Den"
    assert area_device.area_id == "bedroom"
    for item in ("area_12_room_switch", "area_12_channel_3", "area_12_temperature"):
        assert old.entity(item).device_id == area_device.id
        assert old.entity(item).name is None
        assert old.entity(item).area_id is None
    assert old.dev_reg.async_get(temperature.id) is None


@pytest.mark.parametrize("user", ["automations", "scripts"])
async def test_leftover_devices(hass: HomeAssistant, user: str) -> None:
    """Test empty devices are removed, unless an automation or script uses them."""
    old = OldLayout(hass, create_entry(hass, 1))
    old.add("switch", "area_150_preset_1", "Gate On")
    old.add("switch", "area_150_preset_4", "Gate Off")
    old.add("light", "area_12_channel_3", "Kids room Downlights")
    old.add("switch", "area_12_room_switch", "Kids room")
    used = old.device_ids["area_150_preset_4"]
    unused = old.device_ids["area_12_channel_3"]

    target = f"homeassistant.components.dynalite.devices.{user}_with_device"
    with patch(
        target, side_effect=lambda hass, device_id: ["x.y"] * (device_id == used)
    ):
        await setup_entry(hass, old.entry)
    assert old.dev_reg.async_get(unused) is None
    assert old.dev_reg.async_get(used)

    # It is removed at the next start after the automation changed
    assert await hass.config_entries.async_reload(old.entry.entry_id)
    await hass.async_block_till_done()
    assert old.dev_reg.async_get(used) is None
    assert old.area_device(150).id == old.device_ids["area_150_preset_1"]


async def test_two_networks(
    hass: HomeAssistant, entity_registry: er.EntityRegistry
) -> None:
    """Test two networks can have the same areas."""
    for host in ("1.2.3.4", "5.6.7.8"):
        entry = MockConfigEntry(
            domain=DOMAIN, version=2, data={CONF_HOST: host, "area": AREAS}
        )
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entity_registry.async_get_entity_id(
            "light", DOMAIN, f"{entry.entry_id}_area_12_channel_3"
        )


async def test_migrate_panel_temperature(
    hass: HomeAssistant, area_registry: ar.AreaRegistry
) -> None:
    """Test panels from development versions keep their device and its settings."""
    entry = create_entry(hass, 1)
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "temperature": {"panel": {"26": {"name": "Hall"}}}}
    )
    old = OldLayout(hass, entry)
    bedroom = area_registry.async_get_area_by_name("Bedroom").id
    item = "device_fd_26_temperature"
    old.add("sensor", item, "Hall", area_id=bedroom, name_by_user="Hallway")

    await setup_entry(hass, entry)

    entity = old.entity(item)
    assert entity.original_name == "Temperature"
    assert entity.device_id == old.device_ids[item]
    device = old.dev_reg.async_get(entity.device_id)
    assert device.identifiers == {(DOMAIN, "device_fd_26")}
    assert (device.name_by_user, device.area_id) == ("Hallway", bedroom)
    network = old.dev_reg.async_get(device.via_device_id)
    assert network.identifiers == {(DOMAIN, "network")}
