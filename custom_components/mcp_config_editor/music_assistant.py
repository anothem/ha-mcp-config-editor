"""Music Assistant tools (players and sync groups) for MCP Config Editor.

They use the client that Home Assistant's own music_assistant integration
already holds, so there is no extra URL or token, and are only offered while
that integration is loaded. Other settings of players, and anything about
providers, are left alone and never returned.

The server saves some things it cannot use without an error (a group member
that does not exist, for example), so members are checked first and every
change is read back. A change that fails is undone.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
import re
from typing import Any

import probatio

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv, entity_registry as er
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)

from .access import MUSIC_ASSISTANT, require_access
from .common import backup_data, relative_backup, write_lock
from .const import DOMAIN
from .safety import UnsafeConfigError, parse_config_yaml

MUSIC_PROMPT = (
    "For Music Assistant's own settings, use mcp_config_editor__ma_list_players "
    "to see its players and groups, mcp_config_editor__ma_update_player to "
    "rename, enable or disable one, mcp_config_editor__ma_save_group to create "
    "or change a permanent sync group and mcp_config_editor__ma_delete_group to "
    "delete one."
)

_MA_DOMAIN = "music_assistant"
_SYNC_GROUP = "sync_group"
_MEMBERS = "group_members"
_DYNAMIC = "dynamic_members"

# Backups are named ma_player_<id>-<stamp>.yaml and ma_group_<id>-<stamp>.yaml.
_PLAYER_BACKUP = "ma_player_"
_GROUP_BACKUP = "ma_group_"

# The server needs a few seconds to find out what a returning player can do.
_JUST_ENABLED = "If it was only just enabled, wait 10 seconds and try again."

_COMMAND_TIMEOUT = 20
_ENTITY_TIMEOUT = 5


class _MusicError(HomeAssistantError):
    """A Music Assistant tool cannot do what was asked."""


@callback
def music_assistant_loaded(hass: HomeAssistant) -> bool:
    """Return if Home Assistant is connected to a Music Assistant server."""
    return bool(hass.config_entries.async_loaded_entries(_MA_DOMAIN))


def _client(hass: HomeAssistant) -> Any:
    """Return the client of the music_assistant integration."""
    entries = hass.config_entries.async_loaded_entries(_MA_DOMAIN)
    if not entries:
        raise _MusicError("Home Assistant is not connected to Music Assistant.")
    if len(entries) > 1:
        raise _MusicError(
            "Home Assistant is connected to more than one Music Assistant "
            "server, which these tools do not support."
        )
    return entries[0].runtime_data.mass


async def _call[_T](command: Coroutine[Any, Any, _T]) -> _T:
    """Run a command on the server, with its errors as _MusicError."""
    # Only installed when the music_assistant integration is set up.
    from music_assistant_client.exceptions import (  # noqa: PLC0415
        MusicAssistantClientException,
    )
    from music_assistant_models.errors import MusicAssistantError  # noqa: PLC0415

    try:
        async with asyncio.timeout(_COMMAND_TIMEOUT):
            return await command
    except TimeoutError as err:
        raise _MusicError("Music Assistant did not answer in time.") from err
    except (MusicAssistantError, MusicAssistantClientException) as err:
        raise _MusicError(
            f"Music Assistant refused: {err or type(err).__name__}"
        ) from err


# --- reading ------------------------------------------------------------------


def _name(config: Any) -> str:
    return config.name or config.default_name or config.player_id


async def _configs(mass: Any) -> dict[str, Any]:
    """Return the players by id, without the separate protocols of one device."""
    return {
        config.player_id: config
        for config in await _call(mass.config.get_player_configs())
        if config.player_type != "protocol"
    }


def _find(configs: dict[str, Any], player_id: str) -> Any:
    if (config := configs.get(player_id)) is None:
        raise _MusicError(
            f"No Music Assistant player with id '{player_id}'. Use "
            "mcp_config_editor__ma_list_players to see them."
        )
    return config


def _find_group(configs: dict[str, Any], group_id: str) -> Any:
    config = _find(configs, group_id)
    if config.provider.split("--")[0] != _SYNC_GROUP:
        raise _MusicError(
            f"'{_name(config)}' is not a Music Assistant sync group. Only those "
            "can be changed or deleted here."
        )
    return config


async def _group_settings(mass: Any, group_id: str) -> dict[str, Any]:
    """Return a sync group's name, permanent members and dynamic setting."""
    config = await _call(mass.config.get_player_config(group_id))
    if _MEMBERS not in config.values:
        raise _MusicError(f"The members of '{_name(config)}' could not be read.")
    dynamic = config.values.get(_DYNAMIC)
    return {
        "name": _name(config),
        "members": list(config.values[_MEMBERS].value or []),
        "dynamic": bool(dynamic.value) if dynamic else True,
    }


def _entity_id(hass: HomeAssistant, player_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("media_player", _MA_DOMAIN, player_id)


async def _wait_for_entity(
    hass: HomeAssistant, player_id: str, *, present: bool
) -> str | None:
    """Give Home Assistant a moment to add or remove the entity; return its id."""
    try:
        async with asyncio.timeout(_ENTITY_TIMEOUT):
            while (_entity_id(hass, player_id) is not None) != present:
                await asyncio.sleep(0.05)
    except TimeoutError:
        pass
    return _entity_id(hass, player_id)


async def _list(hass: HomeAssistant) -> dict[str, Any]:
    mass = _client(hass)
    result = []
    for player_id, config in (await _configs(mass)).items():
        player = mass.players.get(player_id)
        item = {
            "id": player_id,
            "name": _name(config),
            "type": str(config.player_type),
            "provider": config.provider,
            "enabled": config.enabled,
            "available": bool(player and player.available),
            "entity_id": _entity_id(hass, player_id),
        }
        if player is not None:
            item["outputs"] = [output.name for output in player.output_protocols]
            item["can_group_with"] = sorted(player.can_group_with)
        if config.provider.split("--")[0] == _SYNC_GROUP:
            item["members"] = (await _group_settings(mass, player_id))["members"]
        result.append(item)
    return {"players": result}


# --- changing -----------------------------------------------------------------


async def _backup(
    hass: HomeAssistant, prefix: str, player_id: str, data: dict[str, Any]
) -> str:
    """Back up settings. The id is in the data, as a file name can't hold any id."""
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", player_id)
    return await hass.async_add_executor_job(
        backup_data, hass.config.config_dir, f"{prefix}{safe_id}", data
    )


async def _apply(
    mass: Any,
    player_id: str,
    values: dict[str, Any],
    old: dict[str, Any],
    read: Callable[[Any], Any],
) -> None:
    """Save settings and check them, or put the old ones back and raise."""
    try:
        await _call(mass.config.save_player_config(player_id, values))
        saved = await _call(mass.config.get_player_config(player_id))
        if (now := read(saved)) != values:
            raise _MusicError(f"Music Assistant saved {now} instead.")
    except Exception as err:  # noqa: BLE001 - roll back on any failure
        problem = f"Saving failed: {err}"
        try:
            await _call(mass.config.save_player_config(player_id, old))
            problem += " The previous settings were restored."
        except Exception as undo_err:  # noqa: BLE001
            problem += f" Restoring the previous settings failed: {undo_err}"
        raise _MusicError(problem) from err


def _clean_name(name: str) -> str:
    if not (name := name.strip()):
        raise _MusicError("The name must not be empty.")
    return name


async def _set_player(
    hass: HomeAssistant, player_id: str, wanted: dict[str, Any], dry_run: bool = False
) -> dict[str, Any]:
    """Change a player's custom name (None for its default) and enabled setting."""
    mass = _client(hass)
    async with write_lock(hass):
        config = _find(await _configs(mass), player_id)
        old = {"name": config.name or None, "enabled": config.enabled}
        changes = {key: value for key, value in wanted.items() if value != old[key]}
        entity_id = _entity_id(hass, player_id)
        result = {"id": player_id, "changed": sorted(changes)}
        if dry_run or not changes:
            return {"saved": False, **result, "entity_id": entity_id}
        backup = await _backup(
            hass, _PLAYER_BACKUP, player_id, {"player_id": player_id, **old}
        )
        await _apply(
            mass,
            player_id,
            changes,
            {key: old[key] for key in changes},
            lambda saved: {
                key: (saved.name or None) if key == "name" else saved.enabled
                for key in changes
            },
        )
        if "enabled" in changes:
            removed = entity_id
            entity_id = await _wait_for_entity(
                hass, player_id, present=changes["enabled"]
            )
            if not changes["enabled"] and entity_id is None:
                result["removed_entity_id"] = removed
    config = await _call(mass.config.get_player_config(player_id))
    return {
        "saved": True,
        **result,
        "name": _name(config),
        "enabled": config.enabled,
        "entity_id": entity_id,
        "backup": relative_backup(hass, backup),
    }


def _check_members(
    mass: Any, configs: dict[str, Any], members: list[str], current: list[str]
) -> list[str]:
    """Return the members without duplicates, or raise if they can't be grouped.

    Members that are already in the group may be off or disabled at the moment.
    """
    members = list(dict.fromkeys(members))
    if len(members) < 2:
        raise _MusicError("A group needs at least two different players.")
    online = []
    for player_id in members:
        config = _find(configs, player_id)
        if config.player_type == "group":
            raise _MusicError(f"'{_name(config)}' is a group, not a single player.")
        player = mass.players.get(player_id)
        if config.enabled and player is not None and player.available:
            online.append(player)
        elif player_id not in current:
            problem = "unavailable" if config.enabled else "disabled"
            raise _MusicError(
                f"'{_name(config)}' is {problem}, so it can't be added."
                + (f" {_JUST_ENABLED}" if config.enabled else "")
            )

    def options(player: Any) -> set[str]:
        # A player that follows another one lists nothing; its leader stands in.
        if not player.can_group_with and player.synced_to:
            leader = mass.players.get(player.synced_to)
            return {*leader.can_group_with, leader.player_id} if leader else set()
        return set(player.can_group_with)

    # The same check as the server does when it creates a group.
    first = next((player for player in online if options(player)), None)
    for player in online:
        if player is first:
            continue
        if first is None or not (
            player.player_id in options(first) or first.player_id in options(player)
        ):
            other = first or next(p for p in online if p is not player)
            raise _MusicError(
                f"Music Assistant can't sync '{_name(configs[player.player_id])}' "
                f"with '{_name(configs[other.player_id])}'. {_JUST_ENABLED}"
            )
    return members


async def _create_group(
    hass: HomeAssistant, mass: Any, name: str, members: list[str], dynamic: bool
) -> str:
    """Create a sync group and return its id, or remove it again and raise."""
    player = await _call(
        mass.players.create_group_player(_SYNC_GROUP, name, members, dynamic)
    )
    group_id = player.player_id
    try:
        saved = await _group_settings(mass, group_id)
        if set(saved["members"]) != set(members):
            missing = ", ".join(sorted(set(members) - set(saved["members"])))
            raise _MusicError(f"Music Assistant left out these players: {missing}.")
    except Exception as err:  # noqa: BLE001 - undo on any failure
        problem = f"Creating the group failed: {err}"
        try:
            await _call(mass.players.remove_group_player(group_id))
        except Exception as undo_err:  # noqa: BLE001
            problem += f" Removing it again failed: {undo_err}"
        raise _MusicError(problem) from err
    await _wait_for_entity(hass, group_id, present=True)
    return group_id


async def _save_group(
    hass: HomeAssistant,
    group_id: str | None,
    name: str | None,
    members: list[str] | None,
    dynamic: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    mass = _client(hass)
    name = _clean_name(name) if name is not None else None
    backup: str | None = None
    async with write_lock(hass):
        configs = await _configs(mass)
        if group_id is None:
            if name is None or members is None:
                raise _MusicError("A new group needs a name and members.")
            if existing := next((c for c in configs.values() if _name(c) == name), None):
                raise _MusicError(
                    f"There is already a player or group named '{name}' "
                    f"(id {existing.player_id})."
                )
            members = _check_members(mass, configs, members, [])
            if dry_run:
                return {"saved": False, "created": True, "changed": ["members", "name"]}
            group_id = await _create_group(hass, mass, name, members, dynamic)
            changed = ["members", "name"]
            created = True
        else:
            created = False
            config = _find_group(configs, group_id)
            old = await _group_settings(mass, group_id)
            values: dict[str, Any] = {}
            previous: dict[str, Any] = {}
            if name is not None and name != old["name"]:
                values["name"] = name
                previous["name"] = config.name or None
            if members is not None and set(members) != set(old["members"]):
                values[_MEMBERS] = _check_members(
                    mass, configs, members, old["members"]
                )
                previous[_MEMBERS] = old["members"]
            changed = sorted("members" if key == _MEMBERS else key for key in values)
            if dry_run or not values:
                return {
                    "saved": False,
                    "created": False,
                    "id": group_id,
                    "changed": changed,
                }
            backup = await _backup(
                hass, _GROUP_BACKUP, group_id, {"group_id": group_id, **old}
            )
            await _apply(
                mass,
                group_id,
                values,
                previous,
                lambda saved: {
                    key: saved.name if key == "name" else list(saved.values[key].value)
                    for key in values
                },
            )
        settings = await _group_settings(mass, group_id)
    return {
        "saved": True,
        "created": created,
        "id": group_id,
        "changed": changed,
        "name": settings["name"],
        "members": settings["members"],
        "entity_id": _entity_id(hass, group_id),
        "backup": relative_backup(hass, backup),
    }


async def _delete_group(hass: HomeAssistant, group_id: str) -> dict[str, Any]:
    mass = _client(hass)
    async with write_lock(hass):
        _find_group(await _configs(mass), group_id)
        settings = await _group_settings(mass, group_id)
        entity_id = _entity_id(hass, group_id)
        backup = await _backup(
            hass, _GROUP_BACKUP, group_id, {"group_id": group_id, **settings}
        )
        await _call(mass.players.remove_group_player(group_id))
        if group_id in await _configs(mass):
            raise _MusicError("Music Assistant did not delete the group.")
        await _wait_for_entity(hass, group_id, present=False)
    return {
        "deleted": True,
        "id": group_id,
        "name": settings["name"],
        "entity_id": entity_id,
        "backup": relative_backup(hass, backup),
    }


# --- restoring backups --------------------------------------------------------


def is_music_backup(base: str) -> bool:
    """Return if backups with this base name are of a player or group."""
    return base.startswith((_PLAYER_BACKUP, _GROUP_BACKUP))


def describe_music_backup(base: str, text: str) -> dict[str, Any]:
    """Say which player or group a backup is of, for the list of backups."""
    kind = "player" if base.startswith(_PLAYER_BACKUP) else "group"
    result = {"kind": f"music_assistant_{kind}"}
    try:
        data = parse_config_yaml(text)
    except UnsafeConfigError:
        data = None
    if isinstance(data, dict):
        result |= {"id": data.get(f"{kind}_id"), "name": data.get("name")}
    return result


_PLAYER_BACKUP_SCHEMA = probatio.Schema(
    {
        probatio.Required("player_id"): str,
        probatio.Required("name"): probatio.Any(None, str),
        probatio.Required("enabled"): bool,
    }
)
_GROUP_BACKUP_SCHEMA = probatio.Schema(
    {
        probatio.Required("group_id"): str,
        probatio.Required("name"): str,
        probatio.Required("members"): [str],
        probatio.Required("dynamic"): bool,
    }
)


async def restore_music_backup(
    hass: HomeAssistant, base: str, text: str, dry_run: bool
) -> dict[str, Any]:
    """Put a player's or group's settings back, creating a deleted group again."""
    data = parse_config_yaml(text)
    if base.startswith(_PLAYER_BACKUP):
        data = _PLAYER_BACKUP_SCHEMA(data)
        player_id = data.pop("player_id")
        result = await _set_player(hass, player_id, data, dry_run)
    else:
        data = _GROUP_BACKUP_SCHEMA(data)
        group_id = data.pop("group_id")
        exists = group_id in await _configs(_client(hass))
        result = await _save_group(
            hass, group_id if exists else None, **data, dry_run=dry_run
        )
        if not exists:
            result["note"] = (
                "The group was deleted, so it gets a new id, and its entity id can "
                "be different too."
            )
    return {"restored": result.pop("saved"), **result}


# --- tools --------------------------------------------------------------------


class _MusicTool(Tool):
    integration = DOMAIN

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Check the user, validate the arguments and run the tool."""
        await require_access(hass, llm_context, MUSIC_ASSISTANT)
        args = self.parameters(tool_input.tool_args)
        try:
            return ToolResult(data=await self._run(hass, args))
        except HomeAssistantError as err:
            return ToolResult(data={"error": str(err)}, error=True)

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


class ListPlayersTool(_MusicTool):
    """List Music Assistant's players."""

    name = "mcp_config_editor__ma_list_players"
    title = "List Music Assistant players"
    description = (
        "List Music Assistant's players and groups, including disabled ones, with "
        "their id, name, provider, whether they are enabled and available, the "
        "Home Assistant entity_id, how they can play (outputs), which players "
        "they can be grouped with now (can_group_with) and, for sync groups, the "
        "permanent members."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    parameters = probatio.Schema({})

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _list(hass)


class UpdatePlayerTool(_MusicTool):
    """Rename, enable or disable a player."""

    name = "mcp_config_editor__ma_update_player"
    title = "Update Music Assistant player"
    description = (
        "Rename, enable or disable a Music Assistant player or group. Disabling "
        "one removes its device and entity from Home Assistant, so automations, "
        "scripts and dashboards that use the entity stop working: check for "
        "those and tell the user first. Enabling it again brings the entity "
        "back; it can be unavailable, and can't be grouped, for about 10 seconds. A new name does not "
        "change the entity id. The previous settings are backed up, and put back "
        "if the change fails."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=True, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "id", description="The player's id (from ma_list_players)."
            ): cv.string,
            probatio.Optional(
                "name",
                description="The new name. An empty text goes back to the default name.",
            ): cv.string,
            probatio.Optional(
                "enabled", description="Whether the player is enabled."
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        wanted = {key: args[key] for key in ("name", "enabled") if key in args}
        if not wanted:
            raise _MusicError("Pass name, enabled or both.")
        if "name" in wanted:
            wanted["name"] = wanted["name"].strip() or None
        return await _set_player(hass, args["id"], wanted)


class SaveGroupTool(_MusicTool):
    """Create or change a sync group."""

    name = "mcp_config_editor__ma_save_group"
    title = "Save Music Assistant group"
    description = (
        "Create a permanent Music Assistant sync group, which plays the same "
        "music on several players and gets its own media_player entity, or change "
        "the name or members of one. To only group players for now, use Home "
        "Assistant's media_player.join action instead. Leave id out to create a "
        "group, with a name and members. To change one, pass its id and what "
        "should change; members replaces the whole list. Members must be able to "
        "sync with each other (can_group_with in ma_list_players), and new ones "
        "must be enabled and available. Refused, with nothing changed, if any "
        "member can't be used."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Optional(
                "id",
                description="The id of the group to change. Leave out to create one.",
            ): cv.string,
            probatio.Optional("name", description="The group's name."): cv.string,
            probatio.Optional(
                "members",
                description="The ids of all its players (at least two).",
            ): [cv.string],
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        if "name" not in args and "members" not in args:
            raise _MusicError("Pass name, members or both.")
        return await _save_group(
            hass, args.get("id"), args.get("name"), args.get("members")
        )


class DeleteGroupTool(_MusicTool):
    """Delete a sync group."""

    name = "mcp_config_editor__ma_delete_group"
    title = "Delete Music Assistant group"
    description = (
        "Delete a Music Assistant sync group and its Home Assistant entity. Its "
        "players stay. Its settings are backed up first, but a restored group "
        "gets a new id. Automations, scripts and dashboards that use it are not "
        "changed, so check for those first."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "id", description="The group's id (from ma_list_players)."
            ): cv.string,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _delete_group(hass, args["id"])


MUSIC_TOOLS: tuple[type[_MusicTool], ...] = (
    ListPlayersTool,
    UpdatePlayerTool,
    SaveGroupTool,
    DeleteGroupTool,
)
