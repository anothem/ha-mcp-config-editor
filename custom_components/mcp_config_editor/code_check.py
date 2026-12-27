"""Static check of a community integration's code. Needs no Home Assistant.

The code is only parsed, never imported or run. It is untrusted, and so is any
text in it: a comment or string can hold instructions meant for the assistant
that reads the result. So findings are fixed sentences written here, and the
only things taken from the code are server names, package names and file names,
each reduced to a few harmless characters.

This finds what is written plainly. Code that wants to hide can, so a clean
result means "no obvious warning signs" and never "safe".
"""

from __future__ import annotations

import ast
from collections.abc import Iterable
import json
import re
from typing import Any

MAX_FILES = 3000
MAX_FILE_SIZE = 3 * 1024 * 1024
MAX_TOTAL_SIZE = 40 * 1024 * 1024
_MAX_PLACES = 5
_MAX_LISTED = 40

# Warnings: rare in community integrations, and worth a question to the author.
WARNINGS = {
    "runs_commands": "Runs commands or other programs on the system.",
    "runs_text_as_code": (
        "Turns text or data into code and runs it, which can hide what it does."
    ),
    "reads_private_files": (
        "Names files or settings that hold logins, passwords or tokens of Home "
        "Assistant or the system."
    ),
    "manages_logins": "Creates or changes Home Assistant users or access tokens.",
    "installs_packages": "Installs extra Python packages while it is running.",
    "package_from_link": (
        "Needs a Python package from a link instead of the public package index."
    ),
    "other_programs": "Contains programs or scripts that aren't Python and weren't checked.",
    "hidden_characters": (
        "Contains invisible characters that can make code look different from "
        "what it does."
    ),
    "unreadable_code": "Contains Python code that can't be read, so it wasn't checked.",
    "too_large": "Is too large to check completely.",
}

# Notes: common and often needed, but good to know.
NOTES = {
    "open_endpoint": "Adds an address to Home Assistant that works without logging in.",
    "storage_folder": (
        "Uses Home Assistant's internal storage folder directly. Integrations "
        "often keep their own data there, but logins are stored there too."
    ),
    "browser_code": (
        "Contains JavaScript, which runs in the browser and wasn't checked."
    ),
}

_COMMANDS = re.compile(
    r"^(os\.(system|popen|startfile|exec\w+|spawn\w+|posix_spawnp?|fork)"
    r"|subprocess\.\w+|pty\.\w+|asyncio\.create_subprocess_\w+"
    r"|asyncio\.subprocess\.create_subprocess_\w+)$"
)
_CODE = re.compile(
    r"^(exec|eval|builtins\.(exec|eval)|marshal\.loads?|ctypes\.(CDLL|PyDLL|cdll\.\w+)"
    r"|types\.(CodeType|FunctionType))$"
)
_INSTALLS = re.compile(
    r"(^|\.)(async_process_requirements|async_get_integration_with_requirements"
    r"|install_package)$|^pip\."
)
_LOGINS = re.compile(
    r"\.auth\.(async_create_\w+|async_update_user|async_link_user"
    r"|async_activate_user|async_remove_\w+)$"
)
_PRIVATE = re.compile(
    r"(\.storage[/\\](auth|cloud|core\.|onboarding|application_credentials)"
    r"|(^|[/\\])(secrets\.yaml|\.ssh|\.cloud)([/\\]|$)|/etc/(passwd|shadow)"
    r"|home-assistant_v2\.db|core\.config_entries|^auth_provider\."
    r"|^(SUPERVISOR_TOKEN|HASSIO_TOKEN)$)"
)
_STORAGE = re.compile(r"(^|[/\\])\.storage([/\\]|$)")
_URL = re.compile(r"\b(?:https?|wss?|mqtts?|ftp)://(?:[^/\s@'\"]*@)?([A-Za-z0-9.-]+)")
_HOST = re.compile(r"^(?=.{4,80}$)[a-z0-9-]+(\.[a-z0-9-]+)+$")
_HIDDEN = re.compile("[\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")
_PROGRAMS = (".pyc", ".pyd", ".so", ".dll", ".dylib", ".exe", ".bin", ".sh", ".whl")
_REQUIREMENT = re.compile(r"^\s*([A-Za-z0-9._-]{1,60})")
_VERSION = re.compile(r"==\s*([A-Za-z0-9.+!-]{1,30})")


def clean_path(path: str) -> str:
    """Return a path that is safe to show to an assistant."""
    return re.sub(r"[^A-Za-z0-9._/-]", "?", path)[:100]


def is_code(path: str) -> bool:
    """Return if a file can hold code, or says which packages to install."""
    path = path.lower()
    return path == "manifest.json" or path.endswith(
        (".py", ".pyw", ".js", ".mjs", *_PROGRAMS)
    )


def compare(
    checked: dict[str, str],
    installed: dict[str, str],
    *,
    kept: str | None = None,
    in_use: bool = False,
) -> list[str]:
    """Return the files that aren't what was checked, by their hashes.

    Data files in the folder the Marketplace keeps across updates can differ. An
    integration in use can also have added data files and Python's own cache.
    """
    kept_prefix = f"{kept.strip('/')}/" if kept and kept.strip("/") else None

    def expected(path: str) -> bool:
        if in_use and "__pycache__" in path.split("/"):
            return True
        if is_code(path):
            return False
        return bool(kept_prefix and path.startswith(kept_prefix)) or (
            in_use and path not in checked
        )

    return [
        path
        for path in sorted(checked.keys() | installed.keys())
        if checked.get(path) != installed.get(path) and not expected(path)
    ]


def _dotted(node: ast.AST, names: dict[str, str]) -> str | None:
    """Return the full name of what an expression refers to, if it is a name."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    parts.append(names.get(node.id, node.id))
    return ".".join(reversed(parts))


def _imported_names(tree: ast.AST) -> dict[str, str]:
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    names[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                names[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return names


def _docstrings(tree: ast.AST) -> set[int]:
    """Return the ids of strings that are only documentation."""
    return {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }


def _check_python(source: bytes) -> Iterable[tuple[str, int, str | None]]:
    """Yield (finding or "server", line, server name)."""
    tree = ast.parse(source)
    names = _imported_names(tree)
    ignored = _docstrings(tree)
    # Parts of an f-string that follow a value: f"{name}.storage" is no folder
    continued = {
        id(part)
        for node in ast.walk(tree)
        if isinstance(node, ast.JoinedStr)
        for part in node.values[1:]
    }
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in ignored:
                continue
            text = f"\0{node.value}" if id(node) in continued else node.value
            if _PRIVATE.search(text):
                yield "reads_private_files", line, None
            elif _STORAGE.search(text):
                yield "storage_folder", line, None
            for host in _URL.findall(node.value):
                yield "server", line, host.lower().strip(".")
        elif isinstance(node, (ast.Name, ast.Attribute)) and isinstance(
            node.ctx, ast.Load
        ):
            # Any use counts, not only calls: a function can be passed on.
            name = _dotted(node, names)
            if name is None:
                continue
            if _COMMANDS.match(name) and not name.endswith(
                (".PIPE", ".DEVNULL", ".STDOUT", "Error", "Expired")
            ):
                yield "runs_commands", line, None
            elif _CODE.match(name):
                yield "runs_text_as_code", line, None
            elif _INSTALLS.search(name):
                yield "installs_packages", line, None
            elif _LOGINS.search(name):
                yield "manages_logins", line, None
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if (
                isinstance(node.value, ast.Constant)
                and node.value.value is False
                and any(isinstance(t, ast.Name) and t.id == "requires_auth" for t in targets)
            ):
                yield "open_endpoint", line, None


def _packages(manifest: Any) -> tuple[list[dict[str, str]], bool]:
    """Return the packages a manifest asks for, and if one comes from a link."""
    packages: list[dict[str, str]] = []
    linked = False
    requirements = manifest.get("requirements") if isinstance(manifest, dict) else None
    for item in requirements if isinstance(requirements, list) else []:
        text = str(item)
        linked = linked or "://" in text
        if match := _REQUIREMENT.match(text):
            version = _VERSION.search(text)
            packages.append(
                {"name": match[1], "version": version[1] if version else "any"}
            )
    return packages[:_MAX_LISTED], linked


def check_code(files: dict[str, bytes], *, complete: bool = True) -> dict[str, Any]:
    """Check the files of one integration, by path relative to its folder.

    Set complete to False when some files were left out for their size.
    """
    places: dict[str, list[str]] = {}
    servers: set[str] = set()
    packages: list[dict[str, str]] = []
    checked = 0

    def found(kind: str, path: str, line: int | None = None) -> None:
        place = clean_path(path) + (f":{line}" if line else "")
        if place not in places.setdefault(kind, []):
            places[kind].append(place)

    if not complete:
        places["too_large"] = []
    for path, content in sorted(files.items()):
        lowered = path.lower()
        if lowered.endswith(_PROGRAMS):
            found("other_programs", path)
        elif lowered.endswith((".js", ".mjs")):
            found("browser_code", path)
        elif lowered == "manifest.json":
            try:
                packages, linked = _packages(json.loads(content))
            except (ValueError, RecursionError):
                found("unreadable_code", path)
            else:
                if linked:
                    found("package_from_link", path)
        elif lowered.endswith((".py", ".pyw")):
            checked += 1
            try:
                # Everything is collected first, so a failure can't lose a finding
                for kind, line, server in _check_python(content):
                    if kind != "server":
                        found(kind, path, line)
                    elif server and _HOST.match(server):
                        servers.add(server)
            except (SyntaxError, ValueError, RecursionError, MemoryError):
                found("unreadable_code", path)
            text = content.decode("utf-8", "replace")
            if match := _HIDDEN.search(text):
                found("hidden_characters", path, text.count("\n", 0, match.start()) + 1)

    def listed(kinds: dict[str, str]) -> list[dict[str, Any]]:
        return [
            {
                "code": kind,
                "finding": text,
                "places": places[kind][:_MAX_PLACES],
                "more_places": max(0, len(places[kind]) - _MAX_PLACES),
            }
            for kind, text in kinds.items()
            if kind in places
        ]

    return {
        "warnings": listed(WARNINGS),
        "notes": listed(NOTES),
        "servers": sorted(servers)[:_MAX_LISTED],
        "more_servers": max(0, len(servers) - _MAX_LISTED),
        "packages": packages,
        "python_files_checked": checked,
    }
