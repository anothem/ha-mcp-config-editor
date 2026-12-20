"""Config flow for MCP Config Editor."""

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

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
