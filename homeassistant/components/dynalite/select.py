"""Support for Dynalite areas whose presets are one select."""

from typing import override

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .bridge import DynaliteConfigEntry
from .entity import DynaliteBase, async_setup_entry_base


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: DynaliteConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Record the async_add_entities function to add them later."""
    async_setup_entry_base(
        hass, config_entry, async_add_entities, "select", DynalitePresetSelect
    )


class DynalitePresetSelect(DynaliteBase, SelectEntity):
    """An area's presets: selecting an option recalls a preset."""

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
