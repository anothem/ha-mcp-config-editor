"""A tool that tells an assistant how to use the user's own chimes.

Assistants asked for an announcement with a chime have no place to put the sound
and may host it on the internet. This read-only tool names the folder to use,
lists the sounds in it with the address a speaker can play, and explains the
rest. It never writes a file: the folder is served without a login.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import quote

import probatio

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.helpers.network import NoURLAvailableError, get_url

from .access import SCRIPTS, require_access
from .const import DOMAIN
from .music_assistant import music_assistant_loaded

FOLDER = "sounds"  # in /config/www, which Home Assistant serves as /local
# The types that Music Assistant accepts for a chime
_TYPES = {".mp3", ".wav", ".flac", ".ogg", ".m4a", ".aac"}
_MAX_SOUNDS = 100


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
            f"The user copies the file into www/{FOLDER} with a file app, such as "
            "Samba share or File editor"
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


class ListSoundsTool(Tool):
    """List the sounds that announcements can use."""

    name = "mcp_config_editor__list_sounds"
    title = "List sounds for announcements"
    description = (
        "List the user's own sounds, such as chimes and jingles, with the address "
        "to use in an automation or script. Call this before setting up an "
        "announcement or alert with its own sound: the result also says how to add "
        "a sound and which action plays it here. Sounds belong in www/sounds in "
        "Home Assistant's configuration folder. No tool can put a file there: if "
        "you made or found one, give it to the user to copy there, and use its url "
        "once this lists it. Don't host sounds on GitHub or another website, "
        "because the alert then needs the internet and the file is public. Don't "
        "use media-source:// or /media/ addresses for a chime before an "
        "announcement: they don't work there. Anyone who can reach Home Assistant "
        "can open files in this folder without logging in, so nothing private "
        "belongs in it, such as a recording of someone."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    integration = DOMAIN
    parameters = probatio.Schema({})

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """List them."""
        await require_access(hass, llm_context, SCRIPTS)
        try:
            self.parameters(tool_input.tool_args)
            data = await _list(hass)
        except (probatio.Invalid, HomeAssistantError, OSError) as err:
            return ToolResult(data={"error": str(err)}, error=True)
        return ToolResult(data=data)
