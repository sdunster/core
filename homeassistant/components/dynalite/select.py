"""Support for Dynalite areas whose presets are one select."""

from functools import partial
from typing import Any, override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .bridge import DynaliteBridge, DynaliteConfigEntry
from .const import CONF_AREA, CONF_LIGHT, CONF_TEMPLATE
from .devices import area_from_unique_id
from .entity import DynaliteBase, async_setup_entry_base


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: DynaliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Record the async_add_entities function to add them later."""
    async_setup_entry_base(
        hass, config_entry, async_add_entities, "select", partial(_select, config_entry)
    )


def _select(
    config_entry: DynaliteConfigEntry, device: Any, bridge: DynaliteBridge
) -> DynalitePresetSelect:
    """Return the select of a "select" area, or of a lighting area's presets."""
    area = area_from_unique_id(device.unique_id)
    area_config = (config_entry.data.get(CONF_AREA) or {}).get(str(area)) or {}
    return DynalitePresetSelect(
        device, bridge, lighting=area_config.get(CONF_TEMPLATE) == CONF_LIGHT
    )


class DynalitePresetSelect(DynaliteBase, SelectEntity):
    """An area's presets: selecting an option recalls a preset.

    The main entity of a "select" area's device. In a lighting area the light
    is the main entity, and this is its "Preset" control.
    """

    def __init__(self, device: Any, bridge: DynaliteBridge, lighting: bool) -> None:
        """Initialize the select."""
        super().__init__(device, bridge)
        if lighting:
            del self._attr_name
            self._attr_translation_key = "preset"

    @property
    @override
    def options(self) -> list[str]:
        """Return the area's presets."""
        return self._device.options

    @property
    @override
    def current_option(self) -> str | None:
        """Return the area's current preset, if known."""
        return self._device.current_option

    @override
    async def async_select_option(self, option: str) -> None:
        """Recall a preset."""
        await self._device.async_select_option(option)

    @override
    def initialize_state(self, state: State) -> None:
        """Initialize the current preset from cache."""
        for preset, option in self._device.presets.items():
            if option == state.state:
                self._device.init_level(preset)
                return
