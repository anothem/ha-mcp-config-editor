"""MCP Config Editor.

Adds tools to Home Assistant's own "Home Assistant" LLM API (the admin-only
tool set used by the official MCP Server integration) so that an AI agent can
create, update and delete scripts, automations and scenes.

The tools live in llm.py, which the built-in llm integration discovers as a
platform. They are only offered while this integration's config entry is
loaded, so removing or disabling the integration removes the tools.
"""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .marketplace import async_forget, async_watch_installs


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up MCP Config Editor from a config entry."""
    async_watch_installs(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove the notices and stored checks, nothing would update them any more."""
    await async_forget(hass)
