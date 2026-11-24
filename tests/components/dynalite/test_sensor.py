"""Test Dynalite temperature sensors."""

from datetime import timedelta
from unittest.mock import AsyncMock, Mock, patch

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from homeassistant.components import dynalite
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_FRIENDLY_NAME,
    ATTR_UNIT_OF_MEASUREMENT,
    CONF_HOST,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from .common import create_entity_from_device, create_mock_device

# The released library has no sensor device class to spec the mock on yet
SENSOR_DEVICE_SPEC = [
    "area_name",
    "available",
    "category",
    "name",
    "unique_id",
    "temperature",
    "temperature_mode",
    "init_level",
    "request_temperature",
]


@pytest.fixture
def mock_device() -> Mock:
    """Mock a Dynalite area temperature sensor."""
    mock_dev = create_mock_device("sensor", SENSOR_DEVICE_SPEC)
    mock_dev.temperature = None
    mock_dev.temperature_mode = "passive"

    def mock_init_level(level):
        mock_dev.temperature = level

    mock_dev.init_level = Mock(side_effect=mock_init_level)
    return mock_dev


async def test_sensor_setup(hass: HomeAssistant, mock_device: Mock) -> None:
    """Test the sensor follows the device's temperature."""
    update_func = await create_entity_from_device(hass, mock_device)
    entity_state = hass.states.get("sensor.name")
    assert entity_state.state == STATE_UNKNOWN
    assert entity_state.attributes[ATTR_FRIENDLY_NAME] == mock_device.name
    assert entity_state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.TEMPERATURE
    assert entity_state.attributes["state_class"] == SensorStateClass.MEASUREMENT
    assert (
        entity_state.attributes[ATTR_UNIT_OF_MEASUREMENT] == UnitOfTemperature.CELSIUS
    )
    mock_device.temperature = 30.35
    update_func(mock_device)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.name").state == "30.35"
    mock_device.available = False
    update_func(mock_device)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.name").state == STATE_UNAVAILABLE


async def test_sensor_restore_state(hass: HomeAssistant, mock_device: Mock) -> None:
    """Test the last temperature is restored in its native unit."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.name", "72.5"),
                {"native_value": 22.5, "native_unit_of_measurement": "°C"},
            )
        ],
    )
    await create_entity_from_device(hass, mock_device)
    mock_device.init_level.assert_called_once_with(22.5)
    entity_state = hass.states.get("sensor.name")
    assert entity_state.state == "72.5"
    assert (
        entity_state.attributes[ATTR_UNIT_OF_MEASUREMENT]
        == UnitOfTemperature.FAHRENHEIT
    )


async def test_sensor_restore_nothing(hass: HomeAssistant, mock_device: Mock) -> None:
    """Test a sensor that had no value before the restart stays unknown."""
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State("sensor.name", STATE_UNKNOWN),
                {"native_value": None, "native_unit_of_measurement": "°C"},
            )
        ],
    )
    await create_entity_from_device(hass, mock_device)
    mock_device.init_level.assert_not_called()
    assert hass.states.get("sensor.name").state == STATE_UNKNOWN


async def test_passive_never_requests(
    hass: HomeAssistant, mock_device: Mock, freezer: FrozenDateTimeFactory
) -> None:
    """Test a passive sensor sends nothing, even when polled or updated."""
    await create_entity_from_device(hass, mock_device)
    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": "sensor.name"}, blocking=True
    )
    mock_device.request_temperature.assert_not_called()


async def test_active_requests(
    hass: HomeAssistant, mock_device: Mock, freezer: FrozenDateTimeFactory
) -> None:
    """Test an active sensor asks when added, every 5 minutes, and on demand."""
    mock_device.temperature_mode = "active"
    await create_entity_from_device(hass, mock_device)
    mock_device.request_temperature.assert_called_once_with()
    mock_device.request_temperature.reset_mock()
    freezer.tick(timedelta(minutes=4))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_device.request_temperature.assert_not_called()
    freezer.tick(timedelta(minutes=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_device.request_temperature.assert_called_once_with()
    mock_device.request_temperature.reset_mock()
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": "sensor.name"}, blocking=True
    )
    mock_device.request_temperature.assert_called_once_with()


async def test_active_polling_disabled(
    hass: HomeAssistant, mock_device: Mock, freezer: FrozenDateTimeFactory
) -> None:
    """Test turning polling off stops all requests except update_entity."""
    mock_device.temperature_mode = "active"
    entry = MockConfigEntry(
        domain=dynalite.DOMAIN,
        data={CONF_HOST: "1.2.3.4"},
        pref_disable_polling=True,
    )
    entry.add_to_hass(hass)
    with patch(
        "homeassistant.components.dynalite.bridge.DynaliteDevices"
    ) as mock_dyn_dev:
        mock_dyn_dev().async_setup = AsyncMock(return_value=True)
        mock_dyn_dev.return_value.async_reset = AsyncMock()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        mock_dyn_dev.mock_calls[1][2]["new_device_func"]([mock_device])
    await hass.async_block_till_done()
    assert hass.states.get("sensor.name")
    freezer.tick(timedelta(minutes=10))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    mock_device.request_temperature.assert_not_called()
    await async_setup_component(hass, "homeassistant", {})
    await hass.services.async_call(
        "homeassistant", "update_entity", {"entity_id": "sensor.name"}, blocking=True
    )
    mock_device.request_temperature.assert_called_once_with()


async def test_sensor_name_on_area_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test the sensor is the main entity of its own device, beside the area's."""
    device = create_mock_device("sensor", SENSOR_DEVICE_SPEC)
    device.unique_id = "dynalite_area_23_temperature"
    device.name = "Plant room Temperature"
    device.area_name = "Plant room"
    device.temperature = 26.5
    device.temperature_mode = "passive"
    await create_entity_from_device(hass, device)
    entity_state = hass.states.get("sensor.plant_room_temperature")
    assert entity_state.attributes[ATTR_FRIENDLY_NAME] == "Plant room temperature"
    assert entity_state.state == "26.5"
    entity = entity_registry.async_get("sensor.plant_room_temperature")
    device = device_registry.async_get(entity.device_id)
    assert device.identifiers == {(dynalite.DOMAIN, "area_23_temperature")}
    assert device.name == "Plant room temperature"
    assert device.model == "Temperature sensor"
    gateway = device_registry.async_get(device.via_device_id)
    assert gateway.identifiers == {(dynalite.DOMAIN, "gateway")}
