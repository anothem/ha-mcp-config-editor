"""Helper tools (input_boolean, counter, timer, ...) for MCP Config Editor.

Helpers made in the UI are kept in .storage. These tools change them through
the same storage collections as the UI, so Home Assistant validates them and
adds, updates or removes the entity straight away. Helpers defined in YAML are
listed but not edited.

As with the other tools, the previous settings are backed up before they are
replaced or deleted, and a change that fails is undone.
"""

from __future__ import annotations

from typing import Any

import probatio

from homeassistant.const import CONF_ID, CONF_NAME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.collection import DictStorageCollection
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.util.yaml import dump

from .access import HELPERS, require_access
from .common import (
    backup_data,
    relative_backup,
    storage_collection,
    write_lock,
)
from .const import DOMAIN
from .safety import UnsafeConfigError, parse_config_yaml

HELPER_PROMPT = (
    "For helpers, use mcp_config_editor__list_helpers to read them, "
    "mcp_config_editor__save_helper to create or update one and "
    "mcp_config_editor__delete_helper to delete one."
)

HELPER_TYPES = (
    "input_boolean",
    "input_button",
    "input_datetime",
    "input_number",
    "input_select",
    "input_text",
    "counter",
    "timer",
)

# Helper backups are named helper_<type>_<id>-<stamp>.yaml.
_BACKUP_PREFIX = "helper_"


class _HelperError(HomeAssistantError):
    """A helper tool cannot do what was asked."""


def _collection(hass: HomeAssistant, helper_type: str) -> DictStorageCollection:
    collection = storage_collection(hass, helper_type)
    if not isinstance(collection, DictStorageCollection):
        raise _HelperError(f"{helper_type} is not loaded in Home Assistant.")
    return collection


def _item(
    collection: DictStorageCollection, helper_type: str, helper_id: str
) -> dict[str, Any]:
    """Return a helper made in the UI, or raise."""
    if (item := collection.data.get(helper_id)) is not None:
        return item
    if collection.id_manager.has_id(helper_id):
        raise _HelperError(
            f"The {helper_type} '{helper_id}' is defined in YAML, and these "
            "tools only edit helpers made in the UI."
        )
    raise _HelperError(
        f"No {helper_type} with id '{helper_id}'. Use "
        "mcp_config_editor__list_helpers to see them."
    )


def _config(item: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in item.items() if key != CONF_ID}


def _entity_id(hass: HomeAssistant, helper_type: str, helper_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(helper_type, helper_type, helper_id)


def _check_entity(hass: HomeAssistant, helper_type: str, helper_id: str) -> None:
    """Raise if the helper's entity did not come up (unless it is disabled)."""
    entity_id = _entity_id(hass, helper_type, helper_id)
    entry = er.async_get(hass).async_get(entity_id) if entity_id else None
    if entry is not None and entry.disabled:
        return
    state = hass.states.get(entity_id) if entity_id else None
    if state is None or state.state == STATE_UNAVAILABLE:
        raise _HelperError("The helper's entity is missing or unavailable.")


async def _backup(
    hass: HomeAssistant, helper_type: str, item: dict[str, Any]
) -> str:
    return await hass.async_add_executor_job(
        backup_data,
        hass.config.config_dir,
        f"{_BACKUP_PREFIX}{helper_type}_{item[CONF_ID]}",
        _config(item),
    )


async def _apply_update(
    hass: HomeAssistant, helper_type: str, helper_id: str, config: dict[str, Any]
) -> None:
    """Replace a helper's settings, or put the old ones back and raise."""
    collection = _collection(hass, helper_type)
    old = _config(collection.data[helper_id])
    try:
        await collection.async_update_item(helper_id, config)
        _check_entity(hass, helper_type, helper_id)
    except Exception as err:  # noqa: BLE001 - roll back on any failure
        problem = f"Updating failed: {err}."
        try:
            await collection.async_update_item(helper_id, old)
            problem += " The previous settings were restored."
        except Exception as undo_err:  # noqa: BLE001
            problem += f" Restoring the previous settings failed: {undo_err}."
        raise _HelperError(problem) from err


async def _apply_create(
    hass: HomeAssistant,
    helper_type: str,
    config: dict[str, Any],
    helper_id: str | None = None,
) -> str:
    """Create a helper and return its id, or remove it again and raise.

    Home Assistant makes the id from the name. To bring a helper back with the
    id it had, it is created with that id as its name and then renamed.
    """
    collection = _collection(hass, helper_type)
    before = set(collection.data)
    first = config if helper_id is None else {**config, CONF_NAME: helper_id}
    try:
        item = await collection.async_create_item(first)
        if helper_id is not None:
            if item[CONF_ID] != helper_id:
                raise _HelperError(f"The id '{helper_id}' could not be used.")
            await collection.async_update_item(helper_id, config)
        _check_entity(hass, helper_type, item[CONF_ID])
    except Exception as err:  # noqa: BLE001 - undo on any failure
        problem = f"Creating failed: {err}."
        for new_id in set(collection.data) - before:
            try:
                await collection.async_delete_item(new_id)
            except Exception as undo_err:  # noqa: BLE001
                problem += f" Removing it again failed: {undo_err}."
        raise _HelperError(problem) from err
    return item[CONF_ID]


def _describe(
    hass: HomeAssistant, helper_type: str, helper_id: str
) -> dict[str, Any]:
    entity_id = _entity_id(hass, helper_type, helper_id)
    state = hass.states.get(entity_id) if entity_id else None
    return {
        "type": helper_type,
        "id": helper_id,
        "entity_id": entity_id,
        "state": state.state if state else None,
    }


async def _list(hass: HomeAssistant, only: str | None) -> dict[str, Any]:
    result = []
    for helper_type in (only,) if only else HELPER_TYPES:
        if only is None and storage_collection(hass, helper_type) is None:
            continue
        for item in _collection(hass, helper_type).async_items():
            result.append(
                {
                    **_describe(hass, helper_type, item[CONF_ID]),
                    "editable": True,
                    "config_yaml": dump(_config(item)),
                }
            )
        for state in hass.states.async_all(helper_type):
            if state.attributes.get("editable") is False:
                result.append(
                    {
                        "type": helper_type,
                        "entity_id": state.entity_id,
                        "state": state.state,
                        "editable": False,
                    }
                )
    return {"helpers": result}


async def _save(
    hass: HomeAssistant,
    helper_type: str,
    helper_id: str | None,
    config: Any,
    dry_run: bool,
) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise _HelperError("config_yaml must be a YAML mapping.")
    collection = _collection(hass, helper_type)
    async with write_lock(hass):
        old = (
            _config(_item(collection, helper_type, helper_id))
            if helper_id is not None
            else None
        )
        # Validates with the same schema for creating and updating.
        validated = await collection._process_create_data(dict(config))  # noqa: SLF001
        if dry_run or validated == old:
            return {
                "valid": True,
                "saved": False,
                "changed": validated != old,
                "config_yaml": dump(validated),
            }
        backup: str | None = None
        if helper_id is None:
            helper_id = await _apply_create(hass, helper_type, config)
        else:
            backup = await _backup(hass, helper_type, collection.data[helper_id])
            await _apply_update(hass, helper_type, helper_id, config)
    return {
        "saved": True,
        "created": old is None,
        **_describe(hass, helper_type, helper_id),
        "backup": relative_backup(hass, backup),
    }


async def _delete(
    hass: HomeAssistant, helper_type: str, helper_id: str
) -> dict[str, Any]:
    collection = _collection(hass, helper_type)
    async with write_lock(hass):
        item = _item(collection, helper_type, helper_id)
        entity_id = _entity_id(hass, helper_type, helper_id)
        backup = await _backup(hass, helper_type, item)
        await collection.async_delete_item(helper_id)
    return {
        "deleted": True,
        "type": helper_type,
        "id": helper_id,
        "entity_id": entity_id,
        "backup": relative_backup(hass, backup),
    }


# --- restoring backups --------------------------------------------------------


def helper_for_backup(base: str) -> tuple[str, str] | None:
    """Return the type and id of the helper with backups of this base name."""
    for helper_type in HELPER_TYPES:
        prefix = f"{_BACKUP_PREFIX}{helper_type}_"
        if base.startswith(prefix):
            return helper_type, base.removeprefix(prefix)
    return None


async def restore_helper(
    hass: HomeAssistant, helper_type: str, helper_id: str, text: str, dry_run: bool
) -> dict[str, Any]:
    """Put a helper back as it is in a backup, creating it again if deleted."""
    config = parse_config_yaml(text)
    if not isinstance(config, dict):
        raise _HelperError("The backup does not hold a helper's settings.")
    collection = _collection(hass, helper_type)
    async with write_lock(hass):
        exists = helper_id in collection.data
        if not exists and collection.id_manager.has_id(helper_id):
            _item(collection, helper_type, helper_id)  # raises: it is in YAML now
        validated = await collection._process_create_data(dict(config))  # noqa: SLF001
        changed = not exists or validated != _config(collection.data[helper_id])
        result = {"changed": changed, "created": not exists}
        if dry_run or not changed:
            return {
                "restored": False,
                **result,
                **_describe(hass, helper_type, helper_id),
            }
        backup: str | None = None
        if exists:
            backup = await _backup(hass, helper_type, collection.data[helper_id])
            await _apply_update(hass, helper_type, helper_id, config)
        else:
            await _apply_create(hass, helper_type, config, helper_id)
    return {
        "restored": True,
        **result,
        **_describe(hass, helper_type, helper_id),
        "backup": relative_backup(hass, backup),
    }


# --- tools --------------------------------------------------------------------

_TYPE = probatio.Required("type", description="The type of helper.")


class _HelperTool(Tool):
    integration = DOMAIN

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Check the user, validate the arguments and run the tool."""
        await require_access(hass, llm_context, HELPERS)
        args = self.parameters(tool_input.tool_args)
        try:
            return ToolResult(data=await self._run(hass, args))
        except (probatio.Invalid, HomeAssistantError, UnsafeConfigError) as err:
            return ToolResult(data={"error": str(err)}, error=True)

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class ListHelpersTool(_HelperTool):
    """List helpers."""

    name = "mcp_config_editor__list_helpers"
    title = "List helpers"
    description = (
        "List the helpers (input_boolean, input_button, input_datetime, "
        "input_number, input_select, input_text, counter and timer) with their "
        "type, id, entity_id, state and settings (config_yaml). Helpers defined "
        "in YAML are listed without settings and cannot be edited."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "type", description="List only this type of helper."
            ): probatio.In(list(HELPER_TYPES)),
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _list(hass, args.get("type"))


class SaveHelperTool(_HelperTool):
    """Create or update a helper."""

    name = "mcp_config_editor__save_helper"
    title = "Save helper"
    description = (
        "Create a helper, or replace the settings of an existing one, as "
        "Settings → Devices & services → Helpers does. Leave id out to create "
        "one: Home Assistant makes the id from the name, so check "
        "mcp_config_editor__list_helpers first to avoid a duplicate. To update "
        "one, pass its id and the complete new settings (settings left out are "
        "removed). config_yaml is plain YAML. Every type takes name (required) "
        "and icon. input_boolean: initial. input_number: min and max "
        "(required), step, mode (slider or box), unit_of_measurement, "
        "device_class. input_select: options (required list), initial. "
        "input_text: min and max (length), pattern, mode (text or password), "
        "unit_of_measurement, initial. input_datetime: has_date and has_time "
        "(at least one true), initial. counter: initial, step, minimum, "
        "maximum, restore. timer: duration (such as '00:05:00'), restore. "
        "With initial, the helper goes back to that value at every restart. "
        "The previous settings are backed up, and put back if the update fails."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            _TYPE: probatio.In(list(HELPER_TYPES)),
            probatio.Optional(
                "id",
                description="The id of the helper to update. Leave out to create one.",
            ): cv.string,
            probatio.Required(
                "config_yaml", description="The helper's complete settings as YAML."
            ): cv.string,
            probatio.Optional(
                "dry_run", description="Only validate; do not save.", default=False
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        config = parse_config_yaml(args["config_yaml"])
        return await _save(
            hass, args["type"], args.get("id"), config, args["dry_run"]
        )


class DeleteHelperTool(_HelperTool):
    """Delete a helper."""

    name = "mcp_config_editor__delete_helper"
    title = "Delete helper"
    description = (
        "Delete a helper made in the UI, and its entity. Its settings are backed "
        "up first. Automations, scripts and dashboards that use it are not "
        "changed, so check for those first."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            _TYPE: probatio.In(list(HELPER_TYPES)),
            probatio.Required(
                "id", description="The helper's id (from list_helpers)."
            ): cv.string,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _delete(hass, args["type"], args["id"])


HELPER_TOOLS: tuple[type[_HelperTool], ...] = (
    ListHelpersTool,
    SaveHelperTool,
    DeleteHelperTool,
)
