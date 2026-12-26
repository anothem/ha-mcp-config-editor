"""Run a throwaway Music Assistant server with two simulated speakers.

e2e_test.py starts this with the Python of .venv-ma. It uses Music Assistant's own
test harness (music_assistant.testing), which binds to a free port on
127.0.0.1 and does no network discovery, and its demo player provider.

Prints one line of JSON with the url and token once it is ready, then runs
until stdin closes, so it also stops when the test process dies.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile

# Makes the server load its demo providers.
os.environ["PYTHONDEVMODE"] = "1"

# full_mass_context patches this module, so it must be imported first.
import music_assistant.providers.sendspin.provider  # noqa: E402, F401
from music_assistant.testing import full_mass_context  # noqa: E402
from music_assistant_models.auth import UserRole  # noqa: E402


async def main() -> None:
    """Run the server."""
    with tempfile.TemporaryDirectory() as tmp:
        async with full_mass_context(Path(tmp)) as mass:
            await mass.config.setup_provider("_demo_player_provider")
            async with asyncio.timeout(20):
                while len(list(mass.players)) < 2:
                    await asyncio.sleep(0.1)

            # Home Assistant's own account on the server has the "service" role, but
            # it is only accepted from the Home Assistant app's internal connection. Use
            # another account with that role, so the same permissions apply.
            auth = mass.webserver.auth
            await auth.create_user(
                username="admin", role=UserRole.ADMIN, display_name="Admin"
            )
            user = await auth.create_user(
                username="e2e", role=UserRole.SERVICE, display_name="E2E"
            )
            token = await auth.create_token(user=user, name="e2e", is_long_lived=True)
            print(
                json.dumps({"url": mass.webserver.base_url, "token": token}), flush=True
            )
            await asyncio.to_thread(sys.stdin.read)


asyncio.run(main())
