"""Install a Music Assistant server for the tests, in an environment of its own.

    python3 tests/music_assistant/install_server.py             # the pinned version
    python3 tests/music_assistant/install_server.py --latest    # the newest release

The server is not on PyPI, so it is installed from its source on GitHub. It
pins other versions than Home Assistant does, hence the separate environment
(.venv-ma). Needs uv, git and a C++ compiler, and about 1.5 GB of disk space.
"""

from __future__ import annotations

import argparse
from http.client import HTTPException
import json
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError
import urllib.request

# The version the tests run against by default. A weekly CI run uses --latest.
SERVER_VERSION = "2.11.2"

REPO = "https://github.com/music-assistant/server"
RAW = "https://raw.githubusercontent.com/music-assistant/server"
VENV = Path(__file__).parents[2] / ".venv-ma"


def fetch(url: str) -> tuple[str, bytes]:
    """Return the final URL and the contents, retrying when GitHub is busy."""
    for wait in (2, 5, 15, 30, None):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310
                return response.url, response.read()
        except (OSError, HTTPException) as err:
            # HTTPError is an OSError too. A 404, for example, won't get better.
            busy = not isinstance(err, HTTPError) or err.code == 429 or err.code >= 500
            if wait is None or not busy:
                raise
            print(f"{url}: {err}. Trying again in {wait} seconds.", flush=True)
            time.sleep(wait)
    raise AssertionError("unreachable")


def latest_version() -> str:
    """Return the newest release, from where /releases/latest redirects to."""
    return fetch(f"{REPO}/releases/latest")[0].rsplit("/", 1)[1]


def main() -> None:
    """Install the server."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latest", action="store_true", help="use the newest release")
    version = latest_version() if parser.parse_args().latest else SERVER_VERSION
    print(f"Installing Music Assistant server {version} in {VENV}", flush=True)

    # The server's test harness imports the Sendspin provider, and providers list
    # their requirements in their manifest instead of in the package.
    manifest = f"{RAW}/{version}/music_assistant/providers/sendspin/manifest.json"
    extra = json.loads(fetch(manifest)[1])["requirements"]

    subprocess.run(["uv", "venv", "--clear", "--python", "3.14", VENV], check=True)
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--python",
            VENV,
            "--torch-backend",
            "cpu",  # the default build adds gigabytes of GPU libraries
            f"music-assistant @ {REPO}/archive/refs/tags/{version}.tar.gz",
            "pytest",  # imported by the test harness
            *extra,
        ],
        check=True,
    )


if __name__ == "__main__":
    main()
