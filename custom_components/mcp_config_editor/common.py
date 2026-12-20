"""Helpers shared by the script/automation/scene tools and the dashboard tools."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import time
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.llm import LLMContext
from homeassistant.util.file import write_utf8_file_atomic
from homeassistant.util.yaml import dump

from .const import BACKUP_DIR, DOMAIN, KEEP_BACKUPS_PER_FILE

_LOCK_KEY = f"{DOMAIN}_lock"


def write_lock(hass: HomeAssistant) -> asyncio.Lock:
    """Return the lock that serialises writes."""
    return hass.data.setdefault(_LOCK_KEY, asyncio.Lock())


async def require_admin(hass: HomeAssistant, llm_context: LLMContext) -> None:
    """Defence in depth: the Home Assistant API already requires an admin."""
    context = llm_context.context
    user = (
        await hass.auth.async_get_user(context.user_id)
        if context and context.user_id
        else None
    )
    if user is None or not user.is_admin:
        raise HomeAssistantError("MCP Config Editor tools require an administrator.")


# --- backups, run in the executor -------------------------------------------


def _new_backup_path(config_dir: str, base: str) -> str:
    backup_dir = os.path.join(config_dir, BACKUP_DIR)
    os.makedirs(backup_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    return os.path.join(backup_dir, f"{base}-{stamp}.yaml")


def _prune(backup_path: str, base: str) -> None:
    """Keep the newest copies of this base name only.

    The pattern is exact, so pruning dashboard_kitchen never touches the
    backups of dashboard_kitchen-radio.
    """
    backup_dir = os.path.dirname(backup_path)
    pattern = re.compile(rf"^{re.escape(base)}-\d{{8}}-\d{{6}}-\d{{3}}\.yaml$")
    copies = sorted(name for name in os.listdir(backup_dir) if pattern.match(name))
    for old in copies[:-KEEP_BACKUPS_PER_FILE]:
        os.remove(os.path.join(backup_dir, old))


def backup_file(config_dir: str, path: str) -> str | None:
    """Copy a YAML file to the backup folder and prune old copies."""
    if not os.path.isfile(path):
        return None
    base = os.path.splitext(os.path.basename(path))[0]
    dest = _new_backup_path(config_dir, base)
    shutil.copy2(path, dest)
    _prune(dest, base)
    return dest


def backup_data(config_dir: str, base: str, data: Any) -> str:
    """Write data as YAML to the backup folder and prune old copies."""
    contents = dump(data)
    dest = _new_backup_path(config_dir, base)
    write_utf8_file_atomic(dest, contents)
    _prune(dest, base)
    return dest


def relative_backup(hass: HomeAssistant, backup: str | None) -> str | None:
    """Return the backup path relative to the config folder."""
    return os.path.relpath(backup, hass.config.config_dir) if backup else None
