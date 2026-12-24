"""LLM tools for MCP Config Editor.

The built-in llm integration discovers this platform and asks it for tools
for each LLM API. Tools are offered only for the admin-only "Home Assistant"
API, so they are reachable only by administrator accounts, through the same
OAuth login as the rest of the MCP Server.

Writes follow the same steps as Home Assistant's own script, automation and
scene editors: validate, write the YAML file atomically, then reload. In
addition, the previous file is backed up first, and the change is rolled back
if the reload fails or leaves the entity missing or unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import os
import shutil
from typing import Any

import probatio

from homeassistant.components.llm import LLMTools
from homeassistant.config import (
    AUTOMATION_CONFIG_PATH,
    SCENE_CONFIG_PATH,
    SCRIPT_CONFIG_PATH,
)
from homeassistant.const import CONF_ID, SERVICE_RELOAD, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.llm import (
    LLM_API_HOME_ASSISTANT,
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump, load_yaml

from .common import backup_file, relative_backup, require_admin, write_lock
from .const import DOMAIN
from .dashboards import DASHBOARD_PROMPT, DASHBOARD_TOOLS
from .safety import UnsafeConfigError, check_no_public_webhooks, parse_config_yaml

PROMPT = (
    "Use mcp_config_editor__save_config to create or update scripts, automations "
    "and scenes, and mcp_config_editor__delete_config to delete them. Read the "
    "current configuration first with script__get_config, "
    "automation__get_config or scene__get_config, and send the complete new "
    "configuration, not a partial one. Use dry_run to check a configuration "
    "and see a diff of what would change, without saving it."
)


@dataclass(frozen=True, slots=True)
class _Kind:
    """A kind of configuration that the tools can edit."""

    domain: str
    path: str
    keyed: bool  # scripts.yaml is a mapping; the other files are lists with ids
    platform: str  # entity registry platform of the entities
    ordered_keys: tuple[str, ...]


KINDS: dict[str, _Kind] = {
    "script": _Kind(
        "script",
        SCRIPT_CONFIG_PATH,
        True,
        "script",
        ("alias", "description", "icon", "mode", "fields", "sequence"),
    ),
    "automation": _Kind(
        "automation",
        AUTOMATION_CONFIG_PATH,
        False,
        "automation",
        (
            "alias",
            "description",
            "triggers",
            "trigger",
            "conditions",
            "condition",
            "actions",
            "action",
            "mode",
        ),
    ),
    "scene": _Kind(
        "scene",
        SCENE_CONFIG_PATH,
        False,
        "homeassistant",
        ("name", "icon", "entities"),
    ),
}


# --- file helpers, run in the executor -------------------------------------


def _read(path: str) -> Any:
    if not os.path.isfile(path):
        return None
    return load_yaml(path)


def _read_text(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    with open(path, encoding="utf-8") as file:
        return file.read()


def _write(path: str, data: Any) -> None:
    # Dump before opening the file, so a dump error does not truncate it.
    contents = dump(data)
    write_utf8_file_atomic(path, contents)


def _restore(backup: str, path: str) -> None:
    shutil.copy2(backup, path)


# --- core logic ---------------------------------------------------------------


async def _validate(hass: HomeAssistant, kind: _Kind, key: str, config: dict) -> Any:
    """Validate like the built-in editors do. Raises on invalid config.

    Returns the validated config (for blueprints, with the inputs substituted).
    """
    if kind.domain == "script":
        from homeassistant.components.script.config import (  # noqa: PLC0415
            async_validate_config_item,
        )

        cv.slug(key)
        return await async_validate_config_item(hass, key, config)
    elif kind.domain == "automation":
        from homeassistant.components.automation.config import (  # noqa: PLC0415
            async_validate_config_item,
        )

        return await async_validate_config_item(hass, key, config)
    else:
        from homeassistant.components.scene import (  # noqa: PLC0415
            PLATFORM_SCHEMA as SCENE_PLATFORM_SCHEMA,
        )

        return SCENE_PLATFORM_SCHEMA(config)


def _ordered(kind: _Kind, key: str, config: dict) -> dict:
    """Return the config with the usual keys first, like the editors write."""
    value: dict[str, Any] = {} if kind.keyed else {CONF_ID: key}
    for name in kind.ordered_keys:
        if name in config:
            value[name] = config[name]
    for name, item in config.items():
        if name != CONF_ID and name not in value:
            value[name] = item
    return value


def _put(kind: _Kind, data: Any, key: str, value: dict) -> bool:
    """Insert or replace the entry. Return True if it existed."""
    if kind.keyed:
        existed = key in data
        data[key] = value
        return existed
    for index, current in enumerate(data):
        if isinstance(current, dict) and current.get(CONF_ID) == key:
            data[index] = value
            return True
    data.append(value)
    return False


def _get(kind: _Kind, data: Any, key: str) -> dict | None:
    """Return the current entry, or None if there is none."""
    if kind.keyed:
        return data.get(key)
    for current in data:
        if isinstance(current, dict) and current.get(CONF_ID) == key:
            return current
    return None


def _entry_text(kind: _Kind, key: str, value: dict | None) -> str:
    """Return an entry as it is written in the YAML file."""
    if value is None:
        return ""
    return dump({key: value} if kind.keyed else [value])


def _diff(kind: _Kind, key: str, old: dict | None, new: dict) -> str:
    """Return a unified diff of one entry, or an empty string if it is the same."""
    return "\n".join(
        difflib.unified_diff(
            _entry_text(kind, key, old).splitlines(),
            _entry_text(kind, key, new).splitlines(),
            f"{kind.path} (current)",
            f"{kind.path} (new)",
            lineterm="",
        )
    )


async def _preview(
    hass: HomeAssistant, kind: _Kind, path: str, key: str, value: dict
) -> dict[str, Any]:
    """Return what saving this (already validated) entry would change."""
    async with write_lock(hass):
        data = await _load(hass, kind, path)
        text = await hass.async_add_executor_job(_read_text, path)
    old = _get(kind, data, key)
    diff = _diff(kind, key, old, value)
    result: dict[str, Any] = {
        "valid": True,
        "saved": False,
        "created": old is None,
        "changed": bool(diff),
        "diff": diff,
    }
    if data and text != dump(data):
        result["note"] = (
            f"Saving also rewrites the rest of {kind.path} in Home Assistant's "
            "standard format, as the UI editors do, which drops any comments."
        )
    return result


def _remove(kind: _Kind, data: Any, key: str) -> bool:
    """Remove the entry. Return True if it existed."""
    if kind.keyed:
        return data.pop(key, None) is not None
    for index, current in enumerate(data):
        if isinstance(current, dict) and current.get(CONF_ID) == key:
            data.pop(index)
            return True
    return False


async def _reload(hass: HomeAssistant, kind: _Kind, key: str | None) -> None:
    data = {CONF_ID: key} if kind.domain == "automation" and key else None
    await hass.services.async_call(kind.domain, SERVICE_RELOAD, data, blocking=True)


def _entity_id(hass: HomeAssistant, kind: _Kind, key: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(kind.domain, kind.platform, key)


async def _load(hass: HomeAssistant, kind: _Kind, path: str) -> Any:
    data = await hass.async_add_executor_job(_read, path)
    if not data:
        data = {} if kind.keyed else []
    if kind.keyed and not isinstance(data, dict):
        raise HomeAssistantError(f"{kind.path} is not a mapping; not editing it.")
    if not kind.keyed and not isinstance(data, list):
        raise HomeAssistantError(f"{kind.path} is not a list; not editing it.")
    return data


async def _save(
    hass: HomeAssistant, kind: _Kind, key: str, config: dict, dry_run: bool
) -> dict[str, Any]:
    check_no_public_webhooks(config)
    validated = await _validate(hass, kind, key, config)
    # Check again after validation, which substitutes blueprint inputs.
    check_no_public_webhooks(validated)

    path = hass.config.path(kind.path)
    value = _ordered(kind, key, config)
    if dry_run:
        return await _preview(hass, kind, path, key, value)

    async with write_lock(hass):
        data = await _load(hass, kind, path)
        existed = _put(kind, data, key, value)
        backup = await hass.async_add_executor_job(
            backup_file, hass.config.config_dir, path
        )
        await hass.async_add_executor_job(_write, path, data)

        problem: str | None = None
        try:
            await _reload(hass, kind, key)
        except HomeAssistantError as err:
            problem = f"Reload failed: {err}"
        entity_id = _entity_id(hass, kind, key)
        state = hass.states.get(entity_id) if entity_id else None
        if problem is None and (state is None or state.state == STATE_UNAVAILABLE):
            problem = (
                "After reloading, the entity is missing or unavailable, which "
                "means Home Assistant could not load this configuration."
            )

        if problem is not None:
            if backup is not None:
                await hass.async_add_executor_job(_restore, backup, path)
                await _reload(hass, kind, key)
                problem += " The previous file was restored."
            raise HomeAssistantError(problem)

    return {
        "saved": True,
        "created": not existed,
        "entity_id": entity_id,
        "state": state.state if state else None,
        "backup": relative_backup(hass, backup),
    }


async def _delete(hass: HomeAssistant, kind: _Kind, key: str) -> dict[str, Any]:
    path = hass.config.path(kind.path)
    async with write_lock(hass):
        data = await _load(hass, kind, path)
        if not _remove(kind, data, key):
            raise HomeAssistantError(f"No {kind.domain} with key '{key}' in {kind.path}.")
        backup = await hass.async_add_executor_job(
            backup_file, hass.config.config_dir, path
        )
        await hass.async_add_executor_job(_write, path, data)
        if entity_id := _entity_id(hass, kind, key):
            er.async_get(hass).async_remove(entity_id)
        await _reload(hass, kind, None)
    return {
        "deleted": True,
        "entity_id": entity_id,
        "backup": relative_backup(hass, backup),
    }


# --- tools --------------------------------------------------------------------

_KIND_FIELD = probatio.Required(
    "kind", description="What to edit: script, automation or scene."
)


class SaveConfigTool(Tool):
    """Create or update a script, automation or scene."""

    name = "mcp_config_editor__save_config"
    title = "Save script, automation or scene"
    description = (
        "Create or replace a script, automation or scene, as the built-in "
        "editors do. The configuration is validated first; the file is backed "
        "up, written and reloaded; and the change is rolled back if Home "
        "Assistant cannot load it. key is the script's object id (a slug, so "
        "the entity is script.<key>), or the id of an automation or scene "
        "(for an existing one, use the id from automation__get_config or "
        "scene__get_config). config_yaml is the complete configuration in YAML, "
        "without the id: for a script alias, sequence and so on; for an "
        "automation alias, triggers, conditions, actions and mode; for a scene "
        "name and entities. config_yaml must be plain YAML: tags such as "
        "!include, !env_var, !secret and !input are refused. Webhook triggers "
        "must stay local only (local_only: false is refused). With dry_run, "
        "nothing is saved and the result has a diff of what would change."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=True, open_world=False
    )
    integration = DOMAIN
    parameters = probatio.Schema(
        {
            _KIND_FIELD: probatio.In(list(KINDS)),
            probatio.Required(
                "key", description="Script object id, or automation or scene id."
            ): cv.string,
            probatio.Required(
                "config_yaml", description="The complete configuration as YAML."
            ): cv.string,
            probatio.Optional(
                "dry_run",
                description="Only validate and return a diff; do not save.",
                default=False,
            ): cv.boolean,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Save the configuration."""
        await require_admin(hass, llm_context)
        args = self.parameters(tool_input.tool_args)
        kind = KINDS[args["kind"]]
        try:
            config = parse_config_yaml(args["config_yaml"])
        except UnsafeConfigError as err:
            return ToolResult(data={"error": str(err)}, error=True)
        if not isinstance(config, dict):
            return ToolResult(
                data={"error": "config_yaml must be a YAML mapping."}, error=True
            )
        try:
            result = await _save(hass, kind, args["key"], config, args["dry_run"])
        except (probatio.Invalid, HomeAssistantError, UnsafeConfigError) as err:
            return ToolResult(data={"error": str(err)}, error=True)
        return ToolResult(data=result)


class DeleteConfigTool(Tool):
    """Delete a script, automation or scene."""

    name = "mcp_config_editor__delete_config"
    title = "Delete script, automation or scene"
    description = (
        "Delete a script, automation or scene from its YAML file and remove its "
        "entity. The file is backed up first. key is the script's object id, or "
        "the id of the automation or scene."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    integration = DOMAIN
    parameters = probatio.Schema(
        {
            _KIND_FIELD: probatio.In(list(KINDS)),
            probatio.Required(
                "key", description="Script object id, or automation or scene id."
            ): cv.string,
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Delete the configuration."""
        await require_admin(hass, llm_context)
        args = self.parameters(tool_input.tool_args)
        try:
            result = await _delete(hass, KINDS[args["kind"]], args["key"])
        except HomeAssistantError as err:
            return ToolResult(data={"error": str(err)}, error=True)
        return ToolResult(data=result)


@callback
def async_get_tools(
    hass: HomeAssistant, llm_context: LLMContext, api_id: str
) -> LLMTools | None:
    """Offer the tools in the admin-only Home Assistant API while loaded."""
    if api_id != LLM_API_HOME_ASSISTANT:
        return None
    if not hass.config_entries.async_loaded_entries(DOMAIN):
        return None
    return LLMTools(
        tools=[SaveConfigTool(), DeleteConfigTool(), *(t() for t in DASHBOARD_TOOLS)],
        prompt=f"{PROMPT} {DASHBOARD_PROMPT}",
    )
