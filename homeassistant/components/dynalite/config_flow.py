"""Config flow to configure Dynalite hub."""

import asyncio
from contextlib import suppress
from typing import Any, override

import probatio

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow
from homeassistant.helpers import config_validation as cv

from .bridge import DynaliteConfigEntry
from .const import CONF_PANEL, CONF_TEMPERATURE, DEFAULT_PORT, DOMAIN, LOGGER

CONNECT_TIMEOUT = 10

CONF_TEMPERATURE_PANELS = "temperature_panels"


def parse_box_list(value: str) -> list[int]:
    """Parse box numbers such as '1-6, 10-19, 25'."""
    boxes: set[int] = set()
    for part in value.split(","):
        if not (part := part.strip()):
            continue
        first, _, last = part.partition("-")
        start = int(first)
        end = int(last) if last else start
        if not 0 <= start <= end <= 255:
            raise ValueError(part)
        boxes.update(range(start, end + 1))
    return sorted(boxes)


def format_box_list(boxes: list[int]) -> str:
    """Format box numbers as ranges, such as '1-6, 10-19, 25'."""
    ranges: list[list[int]] = []
    for box in sorted(boxes):
        if ranges and box == ranges[-1][1] + 1:
            ranges[-1][1] = box
        else:
            ranges.append([box, box])
    return ", ".join(
        str(start) if start == end else f"{start}-{end}" for start, end in ranges
    )


class DynaliteFlowHandler(ConfigFlow, domain=DOMAIN):
    """Handle a Dynalite config flow."""

    VERSION = 2
    MINOR_VERSION = 1

    def __init__(self) -> None:
        """Initialize the Dynalite flow."""
        self.host = None

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: DynaliteConfigEntry) -> OptionsFlow:
        """Get the options flow."""
        return DynaliteOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Step when user initializes a integration."""
        if user_input is not None:
            return await self._try_create(user_input)

        schema = probatio.Schema(
            {
                probatio.Required(CONF_HOST): cv.string,
                probatio.Required(CONF_PORT, default=DEFAULT_PORT): probatio.Port(),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    def _abort_if_configured(self, host: str, port: int) -> None:
        """Abort if another entry uses this address. Old entries can lack a port."""
        if any(
            (host, port)
            == (entry.data[CONF_HOST], entry.data.get(CONF_PORT, DEFAULT_PORT))
            for entry in self._async_current_entries()
            if entry.entry_id != self.context.get("entry_id")
        ):
            raise AbortFlow("already_configured")

    async def _try_create(self, info: dict[str, Any]) -> ConfigFlowResult:
        """Try to connect and if successful, create entry."""
        host = info[CONF_HOST]
        port = info.get(CONF_PORT, DEFAULT_PORT)
        self._abort_if_configured(host, port)
        if not await _async_can_connect(host, port):
            LOGGER.error("Unable to connect to the gateway - info=%s", info)
            return self.async_abort(reason="cannot_connect")
        # A reconfigure flow can have taken the address while this one was connecting
        self._abort_if_configured(host, port)
        LOGGER.debug("Creating entry for the bridge - %s", info)
        return self.async_create_entry(title=info[CONF_HOST], data=info)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the gateway's host or port."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            host = user_input[CONF_HOST]
            port = user_input[CONF_PORT]
            if await _async_can_connect(host, port):
                # Checked after connecting, so no other flow can take it first
                self._abort_if_configured(host, port)
                # Keep a title the user chose, but follow the host if it is the default
                title = host if entry.title == entry.data[CONF_HOST] else entry.title
                data_updates = {CONF_HOST: host, CONF_PORT: port}
                # The update listener is only registered after a successful setup
                if entry.update_listeners:
                    return self.async_update_and_abort(
                        entry, title=title, data_updates=data_updates
                    )
                return self.async_update_reload_and_abort(
                    entry, title=title, data_updates=data_updates
                )
            errors["base"] = "cannot_connect"

        schema = probatio.Schema(
            {
                probatio.Required(CONF_HOST): cv.string,
                probatio.Required(CONF_PORT): probatio.Port(),
            }
        )
        suggested = user_input or {
            CONF_HOST: entry.data[CONF_HOST],
            CONF_PORT: entry.data.get(CONF_PORT, DEFAULT_PORT),
        }
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )


async def _async_can_connect(host: str, port: int) -> bool:
    """Check that the gateway accepts a TCP connection, then close it."""
    try:
        async with asyncio.timeout(CONNECT_TIMEOUT):
            _, writer = await asyncio.open_connection(host, port)
    # A malformed host name raises UnicodeError, which is a ValueError
    except OSError, TimeoutError, ValueError:
        LOGGER.debug("Unable to connect to %s:%s", host, port)
        return False
    writer.close()
    with suppress(OSError):
        await writer.wait_closed()
    return True


class DynaliteOptionsFlow(OptionsFlow):
    """Handle the Dynalite options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Edit the panels to read the temperature from."""
        errors: dict[str, str] = {}
        data = self.config_entry.data
        temperature = data.get(CONF_TEMPERATURE, {})
        panels = temperature.get(CONF_PANEL, {})
        if not isinstance(panels, dict):
            panels = {str(box): {} for box in panels}
        if user_input is not None:
            try:
                boxes = parse_box_list(user_input.get(CONF_TEMPERATURE_PANELS, ""))
            except ValueError:
                errors[CONF_TEMPERATURE_PANELS] = "invalid_panels"
            else:
                new_panels = {str(box): panels.get(str(box), {}) for box in boxes}
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data={
                        **data,
                        CONF_TEMPERATURE: {**temperature, CONF_PANEL: new_panels},
                    },
                )
                return self.async_create_entry(data=dict(self.config_entry.options))
            suggested = user_input
        else:
            suggested = {
                CONF_TEMPERATURE_PANELS: format_box_list([int(box) for box in panels])
            }
        schema = probatio.Schema(
            {probatio.Optional(CONF_TEMPERATURE_PANELS): cv.string}
        )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, suggested),
            errors=errors,
        )
