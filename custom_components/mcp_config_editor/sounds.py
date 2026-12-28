"""Tools for the user's own sounds, such as a chime before an announcement.

They live in www/sounds, which Home Assistant serves without a login, because
Music Assistant only accepts a plain web address for a chime. So only audio
files are written there, only from the internet (see download.py), and only
under plain file names.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import time
from typing import Any
from urllib.parse import quote, unquote

import probatio

from homeassistant.config import AUTOMATION_CONFIG_PATH, SCRIPT_CONFIG_PATH
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.util.yaml import load_yaml

from .access import SOUNDS, require_access
from .common import relative_backup, write_lock
from .const import BACKUP_DIR, DOMAIN, KEEP_BACKUPS_PER_FILE
from .download import async_download
from .music_assistant import music_assistant_loaded

FOLDER = "sounds"  # in /config/www, which Home Assistant serves as /local
# The types that Music Assistant accepts for a chime
_TYPES = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
_MAX_SOUNDS = 100
_MAX_SIZE = 5 * 1024 * 1024
_MAX_TOTAL = 50 * 1024 * 1024
# The names and types that can be added
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.-]{0,90}\.(mp3|wav|ogg|flac)")

SOUND_PROMPT = (
    "For an announcement or alert with the user's own chime, call "
    "mcp_config_editor__list_sounds first. mcp_config_editor__add_sound adds one."
)


def _read(www: Path) -> tuple[bool, bool, list[tuple[str, int]]]:
    """Return if the two folders exist, and the names and sizes of the sounds."""
    folder = www / FOLDER
    if not folder.is_dir():
        return www.is_dir(), False, []
    # Home Assistant doesn't serve links
    files = [
        (path.name, path.stat().st_size)
        for path in folder.iterdir()
        if path.suffix.lower() in _TYPES
        and not path.name.startswith(".")
        and path.is_file()
        and not path.is_symlink()
    ]
    return True, True, sorted(files)


@callback
def _served(hass: HomeAssistant) -> bool:
    """Return if /local works: only when the www folder existed at startup."""
    if (http := getattr(hass, "http", None)) is None:
        return False
    return any(r.canonical == "/local" for r in http.app.router.resources())


async def _list(hass: HomeAssistant) -> dict[str, Any]:
    www_exists, folder_exists, files = await hass.async_add_executor_job(
        _read, Path(hass.config.path("www"))
    )
    served = _served(hass)
    try:
        # The same address that Home Assistant gives speakers for its own media
        base = get_url(hass)
    except NoURLAvailableError:
        base = None
    sounds = []
    for name, size in files[:_MAX_SOUNDS]:
        path = f"/local/{FOLDER}/{quote(name)}"
        sounds.append({"file": name, "size": size, "url": f"{base}{path}" if base else path})

    data: dict[str, Any] = {
        "sounds": sounds,
        "folder": f"www/{FOLDER}, next to configuration.yaml",
        "folder_exists": folder_exists,
        "ready": bool(served and base and sounds),
        "to_add_a_sound": (
            "Use mcp_config_editor__add_sound if the file has an https address on the "
            f"internet. Otherwise the user copies it into www/{FOLDER} with a file "
            "app, such as Samba share or File editor"
            + ("" if folder_exists else ", after creating that folder")
            + ("." if www_exists else ". Then they restart Home Assistant.")
        ),
        "to_use_a_sound": (
            "In the action music_assistant.play_announcement, on a Music Assistant "
            "player, set use_pre_announce: true and pre_announce_url to the sound's "
            "url; message and tts_entity_id are what is said after it. To play only "
            "the sound, set url to it and use_pre_announce: false."
            if music_assistant_loaded(hass)
            else "Use the action media_player.play_media with announce: true and the "
            "sound's url as media_content_id (media_content_type: music). Then use "
            "tts.speak for a spoken message, after a delay as long as the sound."
        ),
    }
    if len(files) > _MAX_SOUNDS:
        data["note"] = f"Only the first {_MAX_SOUNDS} of {len(files)} sounds are listed."
    problems = []
    if www_exists and not served:
        problems.append(
            "The addresses don't work until the user restarts Home Assistant, because "
            "the www folder is new."
        )
    if base is None:
        problems.append(
            "Home Assistant doesn't know its own address, so url is only a path. The "
            "user can set it in Settings > System > Network."
        )
    if problems:
        data["problems"] = problems
    return data


# --- adding and deleting -----------------------------------------------------


def _audio_type(data: bytes) -> str | None:
    """Return the type of audio that the contents are, whatever the name says."""
    if data.startswith(b"RIFF") and data[8:12] == b"WAVE":
        return ".wav"
    if data.startswith(b"OggS"):
        return ".ogg"
    if data.startswith(b"fLaC"):
        return ".flac"
    if data.startswith(b"ID3"):
        return ".mp3"
    if (
        len(data) > 3
        and data[0] == 0xFF
        and data[1] & 0xE0 == 0xE0
        and data[1] & 0x18 != 0x08  # MPEG version
        and data[1] & 0x06 == 0x02  # layer III
        and data[2] & 0xF0 != 0xF0  # bitrate
        and data[2] & 0x0C != 0x0C  # sample rate
    ):
        return ".mp3"
    return None


def _check_folder(www: Path) -> Path:
    """Return the folder, unless it is a link to somewhere else."""
    folder = www / FOLDER
    if www.is_symlink() or folder.is_symlink():
        raise HomeAssistantError(
            f"www/{FOLDER} is a link to another folder, so nothing was changed."
        )
    return folder


def _back_up(config_dir: str, path: Path) -> str:
    """Copy a sound to the backup folder, and keep the newest copies of it."""
    folder = Path(config_dir, BACKUP_DIR, FOLDER)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    target = folder / f"{path.stem}-{stamp}{path.suffix}"
    shutil.copy2(path, target)
    pattern = re.compile(
        rf"{re.escape(path.stem)}-\d{{8}}-\d{{6}}-\d{{3}}{re.escape(path.suffix)}"
    )
    copies = sorted(p for p in folder.iterdir() if pattern.fullmatch(p.name))
    for old in copies[:-KEEP_BACKUPS_PER_FILE]:
        old.unlink()
    return str(target)


def _check_target(www: Path, name: str, overwrite: bool, size: int = 0) -> Path:
    """Return where to write a sound, if it may be written."""
    path = _check_folder(www) / name
    exists = os.path.lexists(path)
    if exists and (path.is_symlink() or not path.is_file()):
        raise HomeAssistantError(f"'{name}' exists and isn't a plain file.")
    if exists and not overwrite:
        raise HomeAssistantError(
            f"There already is a sound '{name}'. Choose another name, or set "
            "overwrite if the user wants to replace it."
        )
    others = [other for other in _read(www)[2] if other[0] != name]
    if len(others) >= _MAX_SOUNDS:
        raise HomeAssistantError(f"There are already {len(others)} sounds. Delete some first.")
    if sum(other[1] for other in others) + size > _MAX_TOTAL:
        raise HomeAssistantError(
            f"The sounds would take more than {_MAX_TOTAL // 1024 // 1024} MB. "
            "Delete some first."
        )
    return path


def _write(
    config_dir: str, www: Path, name: str, data: bytes, overwrite: bool
) -> tuple[bool, str | None]:
    """Write a sound. Return if www holds nothing but sounds, and the backup."""
    path = _check_target(www, name, overwrite, len(data))
    path.parent.mkdir(parents=True, exist_ok=True)
    backup = _back_up(config_dir, path) if path.exists() else None
    temporary = path.with_name(f".{name}.tmp")
    temporary.unlink(missing_ok=True)
    try:
        with temporary.open("xb") as file:
            file.write(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return os.listdir(www) == [FOLDER], backup


async def _serve(hass: HomeAssistant, www: Path) -> None:
    """Serve the www folder now, as Home Assistant does from the next start.

    Only for a folder with nothing but sounds. Anything else in it stays out of
    reach until the user restarts, which the result then asks for.
    """
    if "frontend" not in hass.config.components or _served(hass):
        return
    from homeassistant.components.http import StaticPathConfig  # noqa: PLC0415

    await hass.http.async_register_static_paths(
        [StaticPathConfig("/local", str(www), True)]
    )


async def _add(hass: HomeAssistant, address: str, name: str, overwrite: bool) -> dict[str, Any]:
    if not _NAME.fullmatch(name):
        raise HomeAssistantError(
            "name must be a plain file name that ends in .mp3, .wav, .ogg or .flac, "
            "with only letters without accents, digits, spaces, dots, - and _."
        )
    www = Path(hass.config.path("www"))
    # Before the download too, to say so sooner
    await hass.async_add_executor_job(_check_target, www, name, overwrite)
    data = await async_download(address, _MAX_SIZE)
    if (found := _audio_type(data)) != Path(name).suffix:
        raise HomeAssistantError(
            f"The file is {found[1:].upper()} audio, so its name must end in {found}."
            if found
            else "The file isn't MP3, WAV, OGG or FLAC audio, so it wasn't saved."
        )
    async with write_lock(hass):
        only_sounds, backup = await hass.async_add_executor_job(
            _write, hass.config.config_dir, www, name, data, overwrite
        )
        if only_sounds:
            await _serve(hass, www)
        listed = await _list(hass)
    sound = next(sound for sound in listed["sounds"] if sound["file"] == name)
    result = {"added": True, **sound, "to_use_a_sound": listed["to_use_a_sound"]}
    if "problems" in listed:
        result["problems"] = listed["problems"]
    if backup:
        result["replaced_backup"] = relative_backup(hass, backup)
        result["note"] = (
            "It was replaced. A speaker that remembers the old sound may play that "
            "for a while; a new name avoids it."
        )
    return result


def _mentions(value: Any, pattern: re.Pattern[str]) -> bool:
    """Return if the sound's name is anywhere in a configuration."""
    if isinstance(value, dict):
        return any(_mentions(item, pattern) for pair in value.items() for item in pair)
    if isinstance(value, list | tuple):
        return any(_mentions(item, pattern) for item in value)
    return isinstance(value, str) and bool(pattern.search(unquote(value)))


async def _uses(hass: HomeAssistant, name: str) -> list[str]:
    """Return the automations and scripts that mention a sound."""
    # Not the end of a longer name: 'old washer.mp3' isn't 'washer.mp3'
    pattern = re.compile(rf"(?<![\w .-]){re.escape(name)}")

    def load(file: str) -> Any:
        path = hass.config.path(file)
        return load_yaml(path) if os.path.isfile(path) else None

    uses: set[str] = set()
    known: set[str | None] = set()
    # The loaded ones, wherever they are defined
    for domain in ("automation", "script"):
        for entity in getattr(hass.data.get(domain), "entities", ()):
            if _mentions(getattr(entity, "raw_config", None), pattern):
                uses.add(entity.entity_id)
                known |= {entity.entity_id, entity.unique_id}
    # The files, for disabled ones and the inputs of blueprints
    scripts = await hass.async_add_executor_job(load, SCRIPT_CONFIG_PATH)
    for key, config in (scripts if isinstance(scripts, dict) else {}).items():
        if f"script.{key}" not in known and _mentions(config, pattern):
            uses.add(f"script.{key}")
    automations = await hass.async_add_executor_job(load, AUTOMATION_CONFIG_PATH)
    for config in automations if isinstance(automations, list) else []:
        if (
            isinstance(config, dict)
            and str(config.get("id")) not in known
            and _mentions(config, pattern)
        ):
            uses.add(f"automation '{config.get('alias') or config.get('id')}'")
    return sorted(uses)


def _delete(config_dir: str, www: Path, name: str) -> str:
    path = _check_folder(www) / name
    backup = _back_up(config_dir, path)
    path.unlink()
    return backup


async def _remove(hass: HomeAssistant, name: str) -> dict[str, Any]:
    www = Path(hass.config.path("www"))
    async with write_lock(hass):
        # The name is only compared with the listed names, never used as a path
        _, _, files = await hass.async_add_executor_job(_read, www)
        if name not in (file for file, _ in files):
            raise HomeAssistantError(
                f"There is no sound '{name}'. Use mcp_config_editor__list_sounds to see them."
            )
        if uses := await _uses(hass, name):
            raise HomeAssistantError(
                f"'{name}' is still used by {', '.join(uses)}, so it wasn't deleted. "
                "Change those first."
            )
        backup = await hass.async_add_executor_job(
            _delete, hass.config.config_dir, www, name
        )
    return {
        "deleted": True,
        "file": name,
        "backup": relative_backup(hass, backup),
        "to_undo": f"The user can copy the backup into www/{FOLDER} under its old name.",
    }


# --- tools -------------------------------------------------------------------


class _SoundTool(Tool):
    integration = DOMAIN

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Run the tool."""
        await require_access(hass, llm_context, SOUNDS)
        try:
            data = await self._run(hass, self.parameters(tool_input.tool_args))
        except (probatio.Invalid, HomeAssistantError) as err:
            return ToolResult(data={"error": str(err)}, error=True)
        except OSError as err:
            return ToolResult(
                data={"error": f"The file couldn't be read or written: {err.strerror}."},
                error=True,
            )
        return ToolResult(data=data)


class ListSoundsTool(_SoundTool):
    """List the sounds that announcements can use."""

    name = "mcp_config_editor__list_sounds"
    title = "List sounds for announcements"
    description = (
        "List the user's own sounds, such as chimes and jingles, with the address "
        "to use in an automation or script. Call this before setting up an "
        "announcement or alert with its own sound: the result also says how to add "
        "a sound and which action plays it here. Sounds belong in www/sounds in "
        "Home Assistant's configuration folder; mcp_config_editor__add_sound can "
        "put one there. Don't let an alert play a sound from GitHub or another "
        "website, because it then needs the internet. Don't use media-source:// "
        "or /media/ addresses for a chime before an announcement: they don't work "
        "there."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    parameters = probatio.Schema({})

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _list(hass)


class AddSoundTool(_SoundTool):
    """Add a sound from the internet."""

    name = "mcp_config_editor__add_sound"
    title = "Add a sound for announcements"
    description = (
        "Copy a sound, such as a chime, from an https address into www/sounds in "
        "Home Assistant, so announcements can play it without the internet. The "
        "result has the url to use, and the action that plays it. MP3, WAV, OGG "
        "or FLAC, at most 5 MB. url must be the address of the file itself, not "
        "of a page about it (on GitHub, the raw.githubusercontent.com address). "
        "Addresses in the home network are refused. Only use an address that the "
        "user gave or agreed to, and never put private details in one. Anyone who "
        "can reach Home Assistant can open files in this folder without logging "
        "in, so don't add anything private, such as a recording of someone. If "
        "you made a sound yourself and it has no address, don't publish it to get "
        "one: give it to the user to copy into www/sounds. An existing sound is "
        "only replaced with overwrite, and a copy of it is kept."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=True, open_world=True
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "url", description="The https address of the sound file."
            ): cv.string,
            probatio.Required(
                "name", description="The file name to save it as, e.g. 'washer.mp3'."
            ): cv.string,
            probatio.Optional(
                "overwrite",
                default=False,
                description="Replace the sound that has this name.",
            ): cv.boolean,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _add(hass, args["url"], args["name"], args["overwrite"])


class DeleteSoundTool(_SoundTool):
    """Delete a sound."""

    name = "mcp_config_editor__delete_sound"
    title = "Delete a sound"
    description = (
        "Delete a sound from www/sounds. Refused, with a list of the uses, while "
        "an automation or script mentions it. Dashboards and other places aren't "
        "checked. A copy is kept in the backup folder, which the user can put "
        "back by hand."
    )
    annotations = ToolAnnotations(
        read_only=False, destructive=True, idempotent=False, open_world=False
    )
    parameters = probatio.Schema(
        {
            probatio.Required(
                "name",
                description="The file name, exactly as mcp_config_editor__list_sounds "
                "returns it.",
            ): cv.string,
        }
    )

    async def _run(self, hass: HomeAssistant, args: dict[str, Any]) -> dict[str, Any]:
        return await _remove(hass, args["name"])


SOUND_TOOLS = (ListSoundsTool, AddSoundTool, DeleteSoundTool)
