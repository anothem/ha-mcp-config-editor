"""Config flow for MCP Config Editor."""

from typing import Any

import probatio

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import BooleanSelector

from .access import GROUPS, from_settings_screen
from .const import DOMAIN


class McpConfigEditorConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for MCP Config Editor."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm setup."""
        if user_input is not None:
            return self.async_create_entry(title="MCP Config Editor", data={})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the settings screen."""
        return McpConfigEditorOptionsFlow()


class McpConfigEditorOptionsFlow(OptionsFlow):
    """Choose which groups of tools an assistant gets."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show or save the switches, but never for an assistant (see access.py)."""
        if not from_settings_screen():
            return self.async_abort(reason="only_in_settings")
        options = self.config_entry.options
        if user_input is not None:
            return self.async_create_entry(data={**options, **user_input})
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        group, default=options.get(group, True) is True
                    ): BooleanSelector()
                    for group in GROUPS
                }
            ),
        )
