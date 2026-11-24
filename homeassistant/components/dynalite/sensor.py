"""Support for Dynalite area temperatures as sensors."""

from datetime import timedelta
from typing import Any, override

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .bridge import DynaliteBridge, DynaliteConfigEntry
from .const import TEMPERATURE_ACTIVE
from .devices import temperature_identifier
from .entity import DynaliteBase, async_setup_entry_base

# A poll sends one request packet in "active" mode (and nothing in "passive"
# mode). The panels' replies arrive as pushed updates.
SCAN_INTERVAL = timedelta(minutes=5)
MODEL_TEMPERATURE = "Temperature sensor"
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: DynaliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Record the async_add_entities function to add them later."""
    async_setup_entry_base(
        hass, config_entry, async_add_entities, "sensor", DynaliteTemperatureSensor
    )


class DynaliteTemperatureSensor(DynaliteBase, RestoreSensor):
    """Temperature reported by the panels in a Dynalite area.

    In passive mode it only listens: panels report the temperature on their
    own when it changes, so the last value is restored after a restart. In
    active mode it also asks the area on every poll. Every sensor polls (a
    no-op when passive), so switching an area to active in the panel works
    without reloading the entry.
    """

    _attr_should_poll = True
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_suggested_display_precision = 1

    def __init__(self, device: Any, bridge: DynaliteBridge) -> None:
        """Initialize the sensor."""
        super().__init__(device, bridge)
        # The main entity of its own device, "<area> temperature"
        self._attr_name = None

    @property
    @override
    def device_info(self) -> DeviceInfo:
        """Put the sensor on a device of its own, beside the area's device."""
        entry = self.platform.config_entry
        if self._area is None or entry is None:
            return super().device_info
        return self._gateway_child_device_info(
            entry,
            identifiers={temperature_identifier(self._area)},
            model=MODEL_TEMPERATURE,
            translation_key="temperature",
            translation_placeholders={"area_name": self._device.area_name},
        )

    @property
    @override
    def native_value(self) -> float | None:
        """Return the last reported temperature."""
        return self._device.temperature

    @override
    async def async_added_to_hass(self) -> None:
        """Restore the last temperature, and ask for a new one if active."""
        await super().async_added_to_hass()
        last_data = await self.async_get_last_sensor_data()
        if last_data is not None and isinstance(last_data.native_value, (int, float)):
            self._device.init_level(float(last_data.native_value))
        # The first poll is only due after SCAN_INTERVAL, so ask now unless
        # the user turned polling off for the entry.
        entry = self.platform.config_entry
        if entry is not None and not entry.pref_disable_polling:
            await self.async_update()

    async def async_update(self) -> None:
        """Ask an active area for its temperature. Replies arrive as updates."""
        if self._device.temperature_mode == TEMPERATURE_ACTIVE:
            self._device.request_temperature()

    @override
    def initialize_state(self, state: State) -> None:
        """Do nothing: the state may be in a converted unit, see above."""
