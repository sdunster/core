"""Support for the named presets of Dynalite lighting areas as scenes."""

from typing import Any, override

from homeassistant.components.scene import Scene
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
        hass, config_entry, async_add_entities, "scene", DynalitePresetScene
    )


class DynalitePresetScene(DynaliteBase, Scene):
    """A named preset of a lighting area: activating it recalls the preset."""

    @override
    async def async_activate(self, **kwargs: Any) -> None:
        """Recall the preset."""
        await self._device.async_activate()

    @override
    def initialize_state(self, state: State) -> None:
        """Do nothing: the scene restores its last activation itself."""
