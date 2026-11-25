"""Test the area behaviours: on/off lights, preset selects and device names."""

from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from dynalite_devices_lib.switch import DynaliteDualPresetSwitchDevice
import probatio
import pytest
from pytest_homeassistant.common import MockConfigEntry, mock_restore_cache

from homeassistant.components import dynalite
from homeassistant.components.dynalite.convert_config import convert_config
from homeassistant.components.dynalite.schema import AREA_SCHEMA
from homeassistant.components.light import ATTR_COLOR_MODE, ColorMode
from homeassistant.const import ATTR_FRIENDLY_NAME, CONF_HOST, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .common import create_mock_area

DOMAIN = dynalite.DOMAIN

# The released library has no select device class to spec the mock on yet
SELECT_DEVICE_SPEC = [
    "area_name",
    "available",
    "category",
    "current_option",
    "init_level",
    "item_name",
    "name",
    "options",
    "parent",
    "presets",
    "unique_id",
    "async_select_option",
]


async def setup_area(
    hass: HomeAssistant, template: str, device: Mock, **area_config: Any
) -> None:
    """Set up area 12, "Kids room", with a template and its library device."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_HOST: "1.2.3.4",
            "area": {"12": {"name": "Kids room", "template": template, **area_config}},
        },
        version=2,
    )
    entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.dynalite.bridge.DynaliteDevices"
    ) as mock_dyn_dev:
        mock_dyn_dev().async_setup = AsyncMock(return_value=True)
        mock_dyn_dev.return_value.async_reset = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        mock_dyn_dev.mock_calls[1][2]["new_device_func"]([device])
    await hass.async_block_till_done()


def device_of(hass: HomeAssistant, entity_id: str) -> dr.DeviceEntry:
    """Return an entity's device."""
    entity = er.async_get(hass).async_get(entity_id)
    return dr.async_get(hass).async_get(entity.device_id)


@pytest.fixture
def light_device() -> Mock:
    """Mock a "light" template area's library device."""
    device = Mock(spec=DynaliteDualPresetSwitchDevice)
    device.category = "light"
    device.unique_id = "dynalite_area_12_room_light"
    device.item_name = "Lighting"
    device.parent = create_mock_area(12, "Kids room")
    device.is_on = False

    def init_level(level):
        device.is_on = bool(level)

    device.init_level = Mock(side_effect=init_level)
    return device


@pytest.fixture
def select_device() -> Mock:
    """Mock a "select" template area's library device."""
    device = Mock(spec=SELECT_DEVICE_SPEC)
    device.category = "select"
    device.unique_id = "dynalite_area_12_preset_select"
    device.item_name = None
    device.parent = create_mock_area(12, "Kids room")
    device.presets = {1: "On", 4: "Off", 5: "Night"}
    device.options = ["On", "Off", "Night"]
    device.current_option = "On"
    device.async_select_option = AsyncMock()
    return device


async def test_on_off_light(hass: HomeAssistant, light_device: Mock) -> None:
    """Test a "light" area is an on/off light on its area's device."""
    await setup_area(hass, "light", light_device)
    state = hass.states.get("light.kids_room_kids_room_lighting")
    assert state.state == STATE_OFF
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Kids room Lighting"
    assert device_of(hass, "light.kids_room_kids_room_lighting").name == "Kids room"
    for service, method in (
        ("turn_on", "async_turn_on"),
        ("turn_off", "async_turn_off"),
    ):
        await hass.services.async_call(
            "light",
            service,
            {"entity_id": "light.kids_room_kids_room_lighting"},
            blocking=True,
        )
        getattr(light_device, method).assert_awaited_once_with()
    light_device.is_on = True
    light_device.async_turn_on.reset_mock()
    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": "light.kids_room_kids_room_lighting"},
        blocking=True,
    )
    state = hass.states.get("light.kids_room_kids_room_lighting")
    assert state.state == STATE_ON
    assert state.attributes[ATTR_COLOR_MODE] == ColorMode.ONOFF


@pytest.mark.parametrize(("saved", "level"), [(STATE_ON, 1), (STATE_OFF, 0)])
async def test_on_off_light_restore(
    hass: HomeAssistant, light_device: Mock, saved: str, level: int
) -> None:
    """Test an on/off light restores its state."""
    mock_restore_cache(hass, [State("light.kids_room_kids_room_lighting", saved)])
    await setup_area(hass, "light", light_device)
    light_device.init_level.assert_called_once_with(level)


@pytest.mark.parametrize(
    ("template", "item_name", "entity_id", "name"),
    [
        ("select", None, "select.kids_room_kids_room", "Kids room"),
        (
            "light",
            "Preset",
            "select.kids_room_kids_room_preset",
            "Kids room Preset",
        ),
    ],
)
async def test_preset_select(
    hass: HomeAssistant,
    select_device: Mock,
    template: str,
    item_name: str | None,
    entity_id: str,
    name: str,
) -> None:
    """Test a select area's select, and a lighting area's "Preset" select."""
    select_device.item_name = item_name
    await setup_area(hass, template, select_device)
    state = hass.states.get(entity_id)
    assert state.state == "On"
    assert state.attributes["options"] == ["On", "Off", "Night"]
    assert state.attributes[ATTR_FRIENDLY_NAME] == name
    assert device_of(hass, entity_id).name == "Kids room"
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entity_id, "option": "Night"},
        blocking=True,
    )
    select_device.async_select_option.assert_awaited_once_with("Night")


@pytest.mark.parametrize(("saved", "level"), [("Night", 5), ("Gone", None)])
async def test_preset_select_restore(
    hass: HomeAssistant, select_device: Mock, saved: str, level: int | None
) -> None:
    """Test a select restores its preset, if it's still an option."""
    mock_restore_cache(hass, [State("select.kids_room_kids_room", saved)])
    await setup_area(hass, "select", select_device)
    if level is None:
        select_device.init_level.assert_not_called()
    else:
        select_device.init_level.assert_called_once_with(level)


def test_templates_for_the_library() -> None:
    """Test the templates and options are passed to the library."""
    areas = convert_config(
        {
            CONF_HOST: "1.2.3.4",
            "area": {
                "1": {"template": "light", "room_on": "2"},
                "2": {
                    "template": "light",
                    "preset_select": True,
                    "preset_scenes": False,
                },
                "3": {"template": "select"},
            },
            "template": {"light": {"room_off": "5"}},
        }
    )
    assert areas["area"]["1"] == {"template": "light", "room_on": "2"}
    assert areas["area"]["2"] == {
        "template": "light",
        "preset_select": True,
        "preset_scenes": False,
    }
    assert areas["area"]["3"] == {"template": "select"}
    assert areas["template"] == {"light": {"room_off": "5"}}


@pytest.mark.parametrize(
    "area_config",
    [
        {"name": "Gate", "template": "select", "preset_select": True},
        {"name": "Gate", "preset_select": True},
        {"name": "Kids room", "template": "light_select"},
        {"name": "Gate", "template": "select", "room_on": "2"},
    ],
)
def test_invalid_area(area_config: dict[str, Any]) -> None:
    """Test preset_select is only for lighting areas, and light_select is gone."""
    with pytest.raises(probatio.Invalid):
        AREA_SCHEMA({"12": area_config})


def test_valid_lighting_area() -> None:
    """Test a lighting area with a select of its presets."""
    area = {"name": "Kids room", "template": "light", "preset_select": True}
    assert AREA_SCHEMA({"12": area}) == {"12": area}


@pytest.fixture
def scene_device() -> Mock:
    """Mock a lighting area's scene for preset 3, "Dim"."""
    device = Mock(
        spec=["available", "category", "item_name", "name", "parent", "unique_id"]
    )
    device.category = "scene"
    device.unique_id = "dynalite_area_12_preset_3_scene"
    device.item_name = "Dim"
    device.parent = create_mock_area(12, "Kids room")
    device.async_activate = AsyncMock()
    return device


async def test_preset_scene(hass: HomeAssistant, scene_device: Mock) -> None:
    """Test a named preset's scene, on its area's device."""
    await setup_area(hass, "light", scene_device)
    state = hass.states.get("scene.kids_room_kids_room_dim")
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Kids room Dim"
    assert device_of(hass, "scene.kids_room_kids_room_dim").name == "Kids room"
    await hass.services.async_call(
        "scene",
        "turn_on",
        {"entity_id": "scene.kids_room_kids_room_dim"},
        blocking=True,
    )
    scene_device.async_activate.assert_awaited_once_with()
    assert hass.states.get("scene.kids_room_kids_room_dim").state != "unknown"


@pytest.mark.parametrize(
    ("area_config", "valid"),
    [
        ({"template": "light", "preset_scenes": False}, True),
        ({"template": "light", "preset_scenes": True}, True),
        ({"template": "select", "preset_scenes": False}, False),
        ({"template": "room", "preset_select": False}, False),
    ],
)
def test_lighting_only_options(area_config: dict[str, Any], valid: bool) -> None:
    """Test preset_select and preset_scenes are only for lighting areas."""
    area = {"name": "Kids room", **area_config}
    if valid:
        assert AREA_SCHEMA({"12": area}) == {"12": area}
    else:
        with pytest.raises(probatio.Invalid):
            AREA_SCHEMA({"12": area})
