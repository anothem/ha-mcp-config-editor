"""Test Home Assistant's Music Assistant integration against a real server.

Boots a real Home Assistant core and a real Music Assistant server with two
simulated speakers, connects them through Home Assistant's own music_assistant
integration, and changes the server's settings through the client that
integration holds. It pins down the behaviour that tools for Music Assistant
(issue #12) build on, so a change in either project shows up here.

Install the server first with install_server.py.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import socket
import tempfile
from types import MappingProxyType

from homeassistant import bootstrap, runner
from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import device_registry as dr, entity_registry as er

HERE = Path(__file__).parent
SERVER_PYTHON = os.environ.get(
    "MA_SERVER_PYTHON", str(HERE.parents[1] / ".venv-ma" / "bin" / "python")
)
DOMAIN = "music_assistant"


@asynccontextmanager
async def music_assistant_server():
    """Run the server and yield its url and token."""
    process = await asyncio.create_subprocess_exec(
        SERVER_PYTHON,
        "-W",
        "ignore",
        str(HERE / "server.py"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(60):
            while line := await process.stdout.readline():
                if line.startswith(b'{"url"'):
                    break
        assert line, "the Music Assistant server stopped before it was ready"
        yield json.loads(line)
    finally:
        if process.returncode is None:
            process.stdin.close()
            try:
                async with asyncio.timeout(15):
                    await process.wait()
            except TimeoutError:
                process.kill()
                await process.wait()


async def wait_for(what, condition):
    """Wait until the condition holds: the server reports changes as events."""
    try:
        async with asyncio.timeout(15):
            while not (result := condition()):
                await asyncio.sleep(0.05)
    except TimeoutError:
        raise AssertionError(f"timed out waiting for: {what}") from None
    print(f"   {what}: ok")
    return result


async def main() -> None:
    from music_assistant_models.errors import InsufficientPermissions

    with tempfile.TemporaryDirectory() as cfg:
        # A free port, so that this can run at the same time as tests/e2e_test.py
        with socket.create_server(("127.0.0.1", 0)) as sock:
            port = sock.getsockname()[1]
        Path(cfg, "configuration.yaml").write_text(
            "homeassistant:\n  name: Test\n"
            f"http:\n  server_host: 127.0.0.1\n  server_port: {port}\n"
        )
        hass = await bootstrap.async_setup_hass(
            runner.RuntimeConfig(config_dir=cfg, skip_pip=True)
        )
        assert hass is not None
        await hass.async_start()
        try:
            async with music_assistant_server() as server:
                await music_assistant_tests(hass, server, InsufficientPermissions)
        finally:
            await hass.async_stop()
    print("ALL MUSIC ASSISTANT TESTS PASSED")


async def music_assistant_tests(hass, server, refused) -> None:
    print("1. Home Assistant connects and adds the simulated speakers")
    # The config flow signs in with a browser, so add the entry it would create.
    entry = ConfigEntry(
        data={"url": server["url"], "token": server["token"]},
        discovery_keys=MappingProxyType({}),
        domain=DOMAIN,
        minor_version=1,
        options={},
        source=SOURCE_USER,
        subentries_data=None,
        title="Music Assistant",
        unique_id="e2e",
        version=1,
    )
    await hass.config_entries.async_add(entry)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED, (entry.state, entry.reason)
    mass = entry.runtime_data.mass
    print("   server schema:", mass.server_info.schema_version)

    def entity(player_id):
        """Return the player's media_player entity id if it has a state."""
        entity_id = er.async_get(hass).async_get_entity_id("media_player", DOMAIN, player_id)
        return entity_id if entity_id and hass.states.get(entity_id) else None

    def device(player_id):
        return dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, player_id), entry.entry_id
        )

    async def configs():
        return {c.player_id: c for c in await mass.config.get_player_configs()}

    first, second = await configs()
    first_entity = await wait_for("first speaker has an entity", lambda: entity(first))
    second_entity = await wait_for("second speaker has an entity", lambda: entity(second))

    print("2. rename a player, and undo it")
    default_name = (await configs())[first].default_name
    await mass.config.save_player_config(first, {"name": "Kitchen"})
    assert (await configs())[first].name == "Kitchen"
    await wait_for("client has the new name", lambda: mass.players.get(first).name == "Kitchen")
    assert entity(first) == first_entity
    await mass.config.save_player_config(first, {"name": None})
    await wait_for("name is back", lambda: mass.players.get(first).name == default_name)

    print("3. create, change and remove a permanent group")

    async def create_group(members):
        player = await mass.players.create_group_player("sync_group", "Both", members)
        return player.player_id

    async def saved_members(group):
        """Return the permanent members, which are a setting of the group player."""
        config = await mass.config.get_player_config(group)
        return config.values["group_members"].value

    group = await create_group([first, second])
    await wait_for("group has an entity", lambda: entity(group))
    assert (await configs())[group].player_type == "group"
    assert await saved_members(group) == [first, second]
    # players.set_members only changes the current session, so change the setting
    await mass.config.save_player_config(group, {"group_members": [second]})
    assert await saved_members(group) == [second]
    await wait_for(
        "group has the new members",
        lambda: list(mass.players.get(group).group_members) == [second],
    )
    await mass.players.remove_group_player(group)
    await wait_for("group is gone", lambda: not device(group) and not entity(group))
    assert set(await configs()) == {first, second}

    print("4. disabling a player removes it from Home Assistant, enabling brings it back")
    await mass.config.save_player_config(second, {"enabled": False})
    assert (await configs())[second].enabled is False
    await wait_for("device and entity gone", lambda: not device(second) and not entity(second))
    assert hass.states.get(second_entity) is None and entity(first) == first_entity
    # The server leaves out members it cannot use without an error, so a tool must
    # compare the members it asked for with the ones that were saved.
    group = await create_group([first, second])
    assert await saved_members(group) == [first]
    await mass.players.remove_group_player(group)
    await mass.config.save_player_config(second, {"enabled": True})
    await wait_for("same entity id back", lambda: entity(second) == second_entity)
    # takes about 5 seconds, until the server looks for players again
    await wait_for(
        "player is available again",
        lambda: hass.states.get(second_entity).state != STATE_UNAVAILABLE,
    )

    print("5. provider settings are out of reach, and unknown players are refused")
    try:
        await mass.config.save_provider_config("builtin", {"name": "x"}, instance_id="builtin")
    except refused:
        print("   provider change refused: ok")
    else:
        raise AssertionError("the service role could change a provider")
    try:
        await mass.config.save_player_config("no_such_player", {"name": "x"})
    except Exception as err:  # noqa: BLE001
        print("   unknown player refused:", err)
    else:
        raise AssertionError("an unknown player was accepted")
    assert "no_such_player" not in await configs()

    assert await hass.config_entries.async_unload(entry.entry_id)
    print("   unloaded: ok")


asyncio.run(main())
