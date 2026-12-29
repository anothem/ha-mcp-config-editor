"""Which groups of tools are turned on, and who may change that.

The switches are in this integration's options (Settings > Devices & services >
MCP Config Editor > Configure). An assistant can open and submit any
integration's options through Home Assistant's own config__start_flow and
config__configure_flow tools, so the options are only shown and saved for a
request to the address that the settings screen itself uses. Tool calls arrive
at another address (/api/mcp for the MCP Server) or without a request. Anything
that isn't recognised is refused.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.http import current_request
from homeassistant.helpers.llm import LLMContext

from .common import require_admin
from .const import DOMAIN

SCRIPTS = "scripts_automations_scenes"
DASHBOARDS = "dashboards"
HELPERS = "helpers"
BACKUPS = "backups"
MUSIC_ASSISTANT = "music_assistant"
MARKETPLACE = "marketplace"
DISCOVERY = "discovered_devices"
SOUNDS = "sounds"

# The options' keys, in the order of the settings screen, with the names used in errors
GROUPS = {
    SCRIPTS: "scripts, automations and scenes",
    DASHBOARDS: "dashboards",
    HELPERS: "helpers",
    BACKUPS: "backups",
    MUSIC_ASSISTANT: "Music Assistant",
    MARKETPLACE: "the Marketplace",
    DISCOVERY: "discovered devices",
    SOUNDS: "sounds for announcements",
}

_SETTINGS_PATH = "/api/config/config_entries/options/flow"


@callback
def from_settings_screen() -> bool:
    """Return if this runs for a request that the settings screen made."""
    request = current_request.get()
    return request is not None and (
        request.path == _SETTINGS_PATH or request.path.startswith(f"{_SETTINGS_PATH}/")
    )


@callback
def group_enabled(hass: HomeAssistant, group: str) -> bool:
    """Return if a group is on. Groups are on until someone turns them off."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return bool(entries) and entries[0].options.get(group, True) is True


@callback
def disabled_groups(hass: HomeAssistant) -> list[str]:
    """Return the names of the groups that are off."""
    return [name for group, name in GROUPS.items() if not group_enabled(hass, group)]


@callback
def require_group(hass: HomeAssistant, group: str) -> None:
    """Refuse if a group is off."""
    if not group_enabled(hass, group):
        raise HomeAssistantError(
            f"The tools for {GROUPS[group]} are turned off in MCP Config Editor's "
            "settings. Only a person can turn them on, in Settings > Devices & "
            "services > MCP Config Editor > Configure."
        )


async def require_access(
    hass: HomeAssistant, llm_context: LLMContext, group: str
) -> None:
    """Check the user and the group on every call.

    A client can hold on to a tool from before its group was turned off.
    """
    await require_admin(hass, llm_context)
    require_group(hass, group)
