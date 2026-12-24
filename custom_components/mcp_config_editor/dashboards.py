"""Dashboard (Lovelace) tools for MCP Config Editor.

Storage-mode dashboards are kept in .storage, not in YAML files, and the
frontend changes them through the lovelace websocket API. These tools use the
same objects that API uses (the dashboard collection and each dashboard's
LovelaceStorage), so the frontend sees the changes as usual: saving fires
lovelace_updated, and creating or deleting a dashboard updates the sidebar.

As with the other tools, the previous configuration is backed up before it
is replaced or deleted, and a failed save is rolled back. YAML-mode
dashboards are managed in files and are refused.
"""

from __future__ import annotations

import inspect
from typing import Any

import probatio

from homeassistant.components.frontend import DATA_PANELS
from homeassistant.components.lovelace.const import (
    CONF_ALLOW_SINGLE_WORD,
    CONF_URL_PATH,
    DOMAIN as LOVELACE_DOMAIN,
    LOVELACE_DATA,
    MODE_YAML,
    ConfigNotFound,
)
from homeassistant.components.lovelace.dashboard import (
    DashboardsCollection,
    LovelaceConfig,
    LovelaceStorage,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.json import json_dumps
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.util import slugify
from homeassistant.util.json import json_loads
from homeassistant.util.yaml import dump

from .common import backup_data, relative_backup, require_admin, write_lock
from .const import DOMAIN
from .safety import UnsafeConfigError, check_dashboard_config, parse_config_yaml

DASHBOARD_PROMPT = (
    "For dashboards, use mcp_config_editor__list_dashboards and "
    "mcp_config_editor__get_dashboard_config to read them, "
    "mcp_config_editor__create_dashboard to add one, "
    "mcp_config_editor__save_dashboard_config to replace a dashboard's "
    "configuration (read it first and send the complete new configuration), "
    "mcp_config_editor__update_dashboard to change its title, icon, sidebar or "
    "admin-only setting, and mcp_config_editor__delete_dashboard to delete one."
)

# The url_path of the Overview dashboard once it is in storage mode.
OVERVIEW = LOVELACE_DOMAIN

# Dashboard backups are named dashboard_<url_path>-<stamp>.yaml.
BACKUP_PREFIX = "dashboard_"

# The settings update_dashboard can change.
_SETTINGS = ("title", "icon", "show_in_sidebar", "require_admin")

_YAML_MODE = (
    "Dashboard '{}' is in YAML mode: it is managed in a YAML file named in "
    "configuration.yaml, and these tools only edit storage-mode dashboards "
    "(the ones made in the UI)."
)


class _DashboardError(HomeAssistantError):
    """A dashboard tool cannot do what was asked."""


def _dashboards(hass: HomeAssistant) -> dict[str | None, LovelaceConfig]:
    if LOVELACE_DATA not in hass.data:
        raise _DashboardError("Dashboards (lovelace) are not loaded.")
    return hass.data[LOVELACE_DATA].dashboards


def _collection(hass: HomeAssistant) -> DashboardsCollection:
    """Return the collection of storage-mode dashboards.

    Home Assistant keeps it only in the websocket commands it registers, so
    find it through the lovelace/dashboards/create command.
    """
    handlers = hass.data.get("websocket_api") or {}
    entry = handlers.get("lovelace/dashboards/create")
    handler = inspect.unwrap(entry[0]) if entry else None
    owner = getattr(handler, "__self__", None)
    collection = getattr(owner, "storage_collection", None)
    if not isinstance(collection, DashboardsCollection):
        raise _DashboardError(
            "Could not find Home Assistant's dashboard collection."
        )
    return collection


def _storage_dashboard(hass: HomeAssistant, url_path: str) -> LovelaceStorage:
    """Return the storage-mode dashboard at url_path, or raise."""
    dashboard = _dashboards(hass).get(url_path)
    if dashboard is None:
        raise _DashboardError(
            f"No dashboard with url_path '{url_path}'. Use "
            "mcp_config_editor__list_dashboards to see them, or "
            "mcp_config_editor__create_dashboard to add it."
        )
    if dashboard.mode == MODE_YAML or not isinstance(dashboard, LovelaceStorage):
        raise _DashboardError(_YAML_MODE.format(url_path))
    return dashboard


async def _current(dashboard: LovelaceStorage) -> dict[str, Any] | None:
    """Return the saved configuration, or None if there is none yet."""
    try:
        return await dashboard.async_load(False)
    except ConfigNotFound:
        return None


def _collection_item(
    collection: DashboardsCollection, url_path: str
) -> dict[str, Any]:
    """Return the collection's item (the settings) for a dashboard, or raise."""
    for item in collection.async_items():
        if item.get(CONF_URL_PATH) == url_path:
            return item
    raise _DashboardError(f"No storage-mode dashboard at '{url_path}'.")


async def _backup_all(
    hass: HomeAssistant, url_path: str, dashboard: LovelaceStorage
) -> str:
    """Back up a dashboard's settings and configuration together."""
    meta = {
        key: value
        for key, value in (dashboard.config or {}).items()
        if key not in ("id", "mode")
    }
    return await hass.async_add_executor_job(
        backup_data,
        hass.config.config_dir,
        _backup_base(url_path),
        {"dashboard": meta, "config": await _current(dashboard)},
    )


def _backup_base(url_path: str) -> str:
    return f"{BACKUP_PREFIX}{url_path}"


async def _list(hass: HomeAssistant) -> dict[str, Any]:
    dashboards = _dashboards(hass)
    result = []
    for url_path, dashboard in dashboards.items():
        if url_path is None and OVERVIEW in dashboards:
            continue  # a dashboard at "lovelace" replaces the default Overview
        meta = dashboard.config or {}
        try:
            info = await dashboard.async_get_info()
        except HomeAssistantError as err:
            info = {"mode": dashboard.mode, "error": str(err)}
        entry: dict[str, Any] = {
            "url_path": url_path,
            "title": meta.get("title", "Overview" if url_path is None else None),
            "icon": meta.get("icon"),
            "mode": info.get("mode"),
            "views": info.get("views"),
            "show_in_sidebar": meta.get("show_in_sidebar", True),
            "require_admin": meta.get("require_admin", False),
            "editable": url_path is not None
            and isinstance(dashboard, LovelaceStorage),
        }
        if "error" in info:
            entry["error"] = info["error"]
        result.append(entry)
    return {"dashboards": result}


async def _get(hass: HomeAssistant, url_path: str | None) -> dict[str, Any]:
    dashboards = _dashboards(hass)
    if url_path is None:
        dashboard = dashboards.get(OVERVIEW) or dashboards.get(None)
        url_path = OVERVIEW if OVERVIEW in dashboards else None
    else:
        dashboard = dashboards.get(url_path)
    if dashboard is None:
        raise _DashboardError(f"No dashboard with url_path '{url_path}'.")
    if dashboard.mode == MODE_YAML or not isinstance(dashboard, LovelaceStorage):
        # Its file is loaded with secrets resolved, so it is not returned.
        raise _DashboardError(_YAML_MODE.format(url_path))
    config = await _current(dashboard)
    result: dict[str, Any] = {
        "url_path": url_path,
        "mode": "storage" if config is not None else "auto-gen",
        "config_yaml": dump(config) if config is not None else None,
    }
    if config is None:
        result["note"] = (
            "This dashboard has no saved configuration, so Home Assistant "
            "generates one automatically. Saving a configuration replaces it."
        )
    if url_path is None:
        result["editable"] = False
        result["note"] = (
            "This is the default Overview, which is not yet a storage-mode "
            "dashboard, so these tools cannot edit it. Create a new dashboard "
            "instead."
        )
    return result


async def _create(hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
    url_path = args[CONF_URL_PATH]
    suggestion = slugify(url_path, separator="-")
    if url_path != suggestion or "-" not in url_path:
        raise _DashboardError(
            "url_path must be lowercase letters, digits and hyphens, with at "
            f"least one hyphen (for example 'kitchen-tablet'; try '{suggestion}')."
        )
    data = {
        CONF_URL_PATH: url_path,
        "title": args["title"],
        "show_in_sidebar": args["show_in_sidebar"],
        "require_admin": args["require_admin"],
    }
    if args.get("icon"):
        data["icon"] = args["icon"]
    async with write_lock(hass):
        if url_path in _dashboards(hass):
            raise _DashboardError(f"A dashboard at '{url_path}' already exists.")
        item = await _collection(hass).async_create_item(data)
    return {
        "created": True,
        **{key: item.get(key) for key in (CONF_URL_PATH, "title", "icon")},
        "show_in_sidebar": item.get("show_in_sidebar"),
        "require_admin": item.get("require_admin"),
        "next": "Save its views with mcp_config_editor__save_dashboard_config.",
    }


def _settings(item: dict[str, Any]) -> dict[str, Any]:
    return {key: item.get(key) for key in _SETTINGS}


def _settings_applied(
    hass: HomeAssistant, url_path: str, expected: dict[str, Any]
) -> bool:
    """Check that the dashboard and its sidebar panel have these settings."""
    panel = hass.data.get(DATA_PANELS, {}).get(url_path)
    return (
        _settings(_dashboards(hass)[url_path].config or {}) == expected
        and panel is not None
        and panel.sidebar_title == expected["title"]
        and (expected["icon"] is None or panel.sidebar_icon == expected["icon"])
        and panel.show_in_sidebar == expected["show_in_sidebar"]
        and panel.require_admin == expected["require_admin"]
    )


async def _apply_settings(
    hass: HomeAssistant, url_path: str, new: dict[str, Any], backup: str
) -> None:
    """Change a dashboard's settings, or put the old ones back and raise."""
    collection = _collection(hass)
    item = _collection_item(collection, url_path)
    old = _settings(item)
    problem: str | None = None
    try:
        await collection.async_update_item(item["id"], new)
    except Exception as err:  # noqa: BLE001 - roll back on any failure
        problem = f"Updating failed: {err}."
    else:
        if not _settings_applied(hass, url_path, new):
            problem = "The new settings were not applied."
    if problem is None:
        return

    try:
        await collection.async_update_item(item["id"], old)
        restored = _settings_applied(hass, url_path, old)
    except Exception as err:  # noqa: BLE001
        problem += f" Restoring the previous settings failed: {err}."
        restored = False
    if restored:
        problem += " The previous settings were restored."
    else:
        problem += (
            " The previous settings may not be fully restored. A backup "
            f"is at {relative_backup(hass, backup)}."
        )
    raise _DashboardError(problem)


async def _update(hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
    url_path = args[CONF_URL_PATH]
    updates = {key: args[key] for key in _SETTINGS if key in args}
    if not updates:
        raise _DashboardError(f"Give at least one of: {', '.join(_SETTINGS)}.")
    if "title" in updates and not updates["title"].strip():
        raise _DashboardError("title cannot be empty.")
    if updates.get("icon") == "":
        updates["icon"] = None  # the collection removes the icon

    async with write_lock(hass):
        dashboard = _storage_dashboard(hass, url_path)
        collection = _collection(hass)
        updates = collection.UPDATE_SCHEMA(updates)
        old = _settings(_collection_item(collection, url_path))
        new = {**old, **updates}
        if new == old:
            return {"updated": False, "url_path": url_path, **old, "backup": None}

        backup = await _backup_all(hass, url_path, dashboard)
        await _apply_settings(hass, url_path, new, backup)

    return {
        "updated": True,
        "url_path": url_path,
        **new,
        "backup": relative_backup(hass, backup),
    }


def _as_stored(config: dict[str, Any]) -> dict[str, Any]:
    """Check a configuration and return it as .storage (JSON) would hold it."""
    check_dashboard_config(config)
    try:
        return json_loads(json_dumps(config))  # type: ignore[return-value]
    except (TypeError, ValueError) as err:
        raise _DashboardError(f"The configuration is not valid JSON: {err}") from err


async def _apply_config(
    hass: HomeAssistant,
    dashboard: LovelaceStorage,
    config: dict[str, Any] | None,
    backup: str | None,
) -> None:
    """Save a configuration, or put the old one back and raise.

    None means no saved configuration, as for a new dashboard.
    """
    old = await _current(dashboard)
    problem: str | None = None
    try:
        await dashboard.async_save(config)  # type: ignore[arg-type]
    except Exception as err:  # noqa: BLE001 - roll back on any failure
        problem = f"Saving failed: {err}"
    else:
        if await _current(dashboard) != config:
            problem = "The saved configuration did not read back the same."
    if problem is None:
        return

    try:
        await dashboard.async_save(old)  # type: ignore[arg-type]
        problem += " The previous configuration was restored."
    except Exception as err:  # noqa: BLE001
        problem += f" Restoring the previous configuration failed: {err}."
        if backup:
            problem += f" A backup is at {relative_backup(hass, backup)}."
    raise _DashboardError(problem)


async def _save(
    hass: HomeAssistant, url_path: str, config_yaml: str, dry_run: bool
) -> dict[str, Any]:
    config = _as_stored(parse_config_yaml(config_yaml))
    dashboard = _storage_dashboard(hass, url_path)
    async with write_lock(hass):
        old = await _current(dashboard)
        if dry_run:
            return {"valid": True, "saved": False, "changed": config != old}

        backup = (
            await hass.async_add_executor_job(
                backup_data, hass.config.config_dir, _backup_base(url_path), old
            )
            if old is not None
            else None
        )
        await _apply_config(hass, dashboard, config, backup)

    return {
        "saved": True,
        "url_path": url_path,
        "views": len(config.get("views", [])),
        "backup": relative_backup(hass, backup),
    }


async def _delete(hass: HomeAssistant, url_path: str) -> dict[str, Any]:
    if url_path == OVERVIEW:
        raise _DashboardError(
            "The Overview dashboard is not deleted by these tools. Replace its "
            "configuration with mcp_config_editor__save_dashboard_config instead."
        )
    async with write_lock(hass):
        dashboard = _storage_dashboard(hass, url_path)
        collection = _collection(hass)
        item_id = _collection_item(collection, url_path)["id"]
        backup = await _backup_all(hass, url_path, dashboard)
        await collection.async_delete_item(item_id)
    return {"deleted": True, "url_path": url_path, "backup": relative_backup(hass, backup)}


async def restore_dashboard(
    hass: HomeAssistant, url_path: str, text: str, dry_run: bool
) -> dict[str, Any]:
    """Put a dashboard back as it is in a backup.

    A backup holds the configuration alone (made before saving a new one), or
    the settings and configuration (made before changing the settings or
    deleting the dashboard). With the settings, a deleted dashboard is created
    again.
    """
    data = parse_config_yaml(text)
    settings: dict[str, Any] | None = None
    if isinstance(data, dict) and set(data) == {"dashboard", "config"}:
        settings = _settings(data["dashboard"])
        data = data["config"]
    config = _as_stored(data) if data is not None else None

    async with write_lock(hass):
        exists = url_path in _dashboards(hass)
        if not exists and settings is None:
            raise _DashboardError(
                f"There is no dashboard at '{url_path}' now, and this backup has "
                "only its configuration. Restore a backup made when it was "
                "deleted, or create the dashboard first."
            )
        result: dict[str, Any] = {
            "url_path": url_path,
            "created": not exists,
            "restores": "settings and configuration" if settings else "configuration",
            "views": len((config or {}).get("views", [])),
        }
        if exists:
            dashboard = _storage_dashboard(hass, url_path)
            old = await _current(dashboard)
            item = _collection_item(_collection(hass), url_path)
            changed = config != old or settings not in (None, _settings(item))
        else:
            changed = True
        if dry_run or not changed:
            return {"restored": False, "changed": changed, **result}

        backup: str | None = None
        if exists:
            backup = await _backup_all(hass, url_path, dashboard)
            await _apply_config(hass, dashboard, config, backup)
            if settings is not None:
                try:
                    await _apply_settings(hass, url_path, settings, backup)
                except _DashboardError:
                    await _apply_config(hass, dashboard, old, backup)
                    raise
        else:
            collection = _collection(hass)
            item = await collection.async_create_item(
                {
                    **{k: v for k, v in settings.items() if v is not None},
                    CONF_URL_PATH: url_path,
                    # Home Assistant's own Map dashboard has no hyphen.
                    CONF_ALLOW_SINGLE_WORD: True,
                }
            )
            try:
                await _apply_config(
                    hass, _storage_dashboard(hass, url_path), config, None
                )
            except _DashboardError:
                await collection.async_delete_item(item["id"])
                raise
    return {
        "restored": True,
        "changed": True,
        **result,
        "backup": relative_backup(hass, backup),
    }


# --- tools --------------------------------------------------------------------

_URL_PATH = probatio.Required(
    "url_path",
    description="The dashboard's url_path, as in /<url_path> (from list_dashboards).",
)

_ERRORS = (probatio.Invalid, HomeAssistantError, UnsafeConfigError, ValueError)


class _DashboardTool(Tool):
    integration = DOMAIN

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Check the user, validate the arguments and run the tool."""
        await require_admin(hass, llm_context)
        args = self.parameters(tool_input.tool_args)
        try:
            return ToolResult(data=await self._run(hass, args))
        except _ERRORS as err:
            return ToolResult(data={"error": str(err)}, error=True)

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class ListDashboardsTool(_DashboardTool):
    """List dashboards."""

    name = "mcp_config_editor__list_dashboards"
    title = "List dashboards"
    description = (
        "List the dashboards with their url_path, title, icon, mode (storage, "
        "yaml or auto-gen), number of views, sidebar and admin settings, and "
        "whether these tools can edit them (storage mode only)."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    parameters = probatio.Schema({})

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _list(hass)


class GetDashboardConfigTool(_DashboardTool):
    """Get a dashboard's configuration."""

    name = "mcp_config_editor__get_dashboard_config"
    title = "Get dashboard configuration"
    description = (
        "Return a storage-mode dashboard's configuration as YAML (config_yaml), "
        "as shown in the dashboard's raw configuration editor. Leave url_path "
        "out for the Overview. YAML-mode dashboards are not returned."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "url_path",
                description="The dashboard's url_path. Leave out for the Overview.",
            ): cv.string,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _get(hass, args.get("url_path"))


class CreateDashboardTool(_DashboardTool):
    """Create a storage-mode dashboard."""

    name = "mcp_config_editor__create_dashboard"
    title = "Create dashboard"
    description = (
        "Create a new, empty storage-mode dashboard, as Settings → Dashboards "
        "→ Add dashboard does, then fill it with "
        "mcp_config_editor__save_dashboard_config. url_path is the address "
        "(/<url_path>): lowercase, with at least one hyphen, such as "
        "'kitchen-tablet'. icon is an mdi icon such as 'mdi:radio'. A "
        "dashboard is visible to all users unless require_admin is true."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=False, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            _URL_PATH: cv.string,
            probatio.Required("title", description="Title in the sidebar."): cv.string,
            probatio.Optional("icon", description="An mdi icon, e.g. mdi:radio."): cv.string,
            probatio.Optional(
                "show_in_sidebar", description="Show it in the sidebar.", default=True
            ): cv.boolean,
            probatio.Optional(
                "require_admin",
                description="Only administrators can see it.",
                default=False,
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _create(hass, args)


class UpdateDashboardTool(_DashboardTool):
    """Change a storage-mode dashboard's settings."""

    name = "mcp_config_editor__update_dashboard"
    title = "Update dashboard settings"
    description = (
        "Change a storage-mode dashboard's title, icon, sidebar visibility or "
        "admin-only setting, as Settings → Dashboards does. Settings left out "
        "stay as they are, and its views are not touched. The previous settings "
        "are backed up and restored if the update fails. The url_path cannot be "
        "changed. To change the Overview, pass url_path 'lovelace' (only once "
        "it is a storage-mode dashboard)."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=True, open_world=False
    )
    parameters = probatio.Schema(
        {
            _URL_PATH: cv.string,
            probatio.Optional("title", description="New title in the sidebar."): cv.string,
            probatio.Optional(
                "icon",
                description="New mdi icon, e.g. mdi:radio. An empty string removes it.",
            ): cv.string,
            probatio.Optional(
                "show_in_sidebar", description="Show it in the sidebar."
            ): cv.boolean,
            probatio.Optional(
                "require_admin", description="Only administrators can see it."
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _update(hass, args)


class SaveDashboardConfigTool(_DashboardTool):
    """Replace a storage-mode dashboard's configuration."""

    name = "mcp_config_editor__save_dashboard_config"
    title = "Save dashboard configuration"
    description = (
        "Replace the whole configuration of a storage-mode dashboard, as its "
        "raw configuration editor does. The previous configuration is backed "
        "up and restored if saving fails, and open dashboards refresh. "
        "config_yaml is the complete configuration in YAML, with views (a list "
        "of views, each with cards or sections) or a strategy. It must be plain "
        "YAML: tags such as !include, !secret, !env_var and !input are refused. "
        "To change the Overview, pass url_path 'lovelace' (only once it is a "
        "storage-mode dashboard). Use dry_run to check without saving."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=True, open_world=False
    )
    parameters = probatio.Schema(
        {
            _URL_PATH: cv.string,
            probatio.Required(
                "config_yaml", description="The complete dashboard configuration as YAML."
            ): cv.string,
            probatio.Optional(
                "dry_run", description="Only validate; do not save.", default=False
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _save(hass, args["url_path"], args["config_yaml"], args["dry_run"])


class DeleteDashboardTool(_DashboardTool):
    """Delete a storage-mode dashboard."""

    name = "mcp_config_editor__delete_dashboard"
    title = "Delete dashboard"
    description = (
        "Delete a storage-mode dashboard and its configuration. Its settings "
        "and configuration are backed up first. The Overview and YAML-mode "
        "dashboards are refused."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema({_URL_PATH: cv.string})

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _delete(hass, args["url_path"])


DASHBOARD_TOOLS: tuple[type[_DashboardTool], ...] = (
    ListDashboardsTool,
    GetDashboardConfigTool,
    CreateDashboardTool,
    UpdateDashboardTool,
    SaveDashboardConfigTool,
    DeleteDashboardTool,
)
