"""Test the Music Assistant tools, and what they build on, against a real server.

Boots a real Home Assistant core and a real Music Assistant server with two
simulated speakers, connects them through Home Assistant's own music_assistant
integration, and changes the server's settings through the client that
integration holds. Steps 1-5 pin down the behaviour that the tools build on, so
a change in either project shows up here; the later steps test the tools.

Install the server first with install_server.py.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
from types import MappingProxyType

from aiohttp import web

from homeassistant import bootstrap, runner
from homeassistant.components.http.static import RESPONSE_CACHE
from homeassistant.config_entries import SOURCE_USER, ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    llm,
)

HERE = Path(__file__).parent
SERVER_PYTHON = os.environ.get(
    "MA_SERVER_PYTHON", str(HERE.parents[1] / ".venv-ma" / "bin" / "python")
)
DOMAIN = "music_assistant"
sys.path.insert(0, str(HERE.parent))
from sound_website import tone, website  # noqa: E402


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


async def tool_tests(hass, entry, first, second, entity, configs) -> None:
    mass = entry.runtime_data.mass
    print("6. the tools are offered to admins while Music Assistant is connected")
    flow = await hass.config_entries.flow.async_init(
        "mcp_config_editor", context={"source": SOURCE_USER}
    )
    await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()
    admin = await hass.auth.async_create_user("Admin", group_ids=["system-admin"])

    async def get_api():
        return await llm.async_get_api(
            hass,
            "homeassistant",
            llm.LLMContext(
                platform="mcp_server",
                context=Context(user_id=admin.id),
                language="en",
                assistant="conversation",
                device_id=None,
            ),
        )

    def music_tools(api):
        return [t.name.split("__")[1] for t in api.tools if "__ma_" in t.name]

    api = await get_api()
    expected = ["ma_list_players", "ma_update_player", "ma_save_group", "ma_delete_group"]
    assert music_tools(api) == expected, music_tools(api)

    async def call(tool, error=False, **args):
        result = await api.async_call_tool(
            llm.ToolInput(tool_name=f"mcp_config_editor__{tool}", tool_args=args)
        )
        print("  ", tool, args, "->", result.data)
        assert bool(result.error) is error, result.data
        return result.data["error"] if error else result.data

    async def players():
        return {p["id"]: p for p in (await call("ma_list_players"))["players"]}

    async def last_backup(kind, player_id):
        groups = (await call("list_backups"))["backups"]
        group = next(g for g in groups if g["kind"] == kind and g["id"] == player_id)
        return group["backups"][0]["backup"]

    # after step 4 this takes about 7 seconds
    await wait_for("players can sync", lambda: mass.players.get(first).can_group_with)
    listed = await players()
    assert set(listed) == {first, second}
    assert listed[first]["entity_id"] == entity(first) and listed[first]["available"]
    assert listed[first]["can_group_with"] == [second]
    default_name = listed[first]["name"]

    print("7. rename a player, go back to the default name, and restore a backup")
    data = await call("ma_update_player", id=first, name="Kitchen")
    assert data["saved"] and data["changed"] == ["name"] and data["name"] == "Kitchen"
    data = await call("ma_update_player", id=first, name="Kitchen")
    assert not data["saved"] and data["changed"] == []
    data = await call("ma_update_player", id=first, name=" ")
    assert data["name"] == default_name and (await configs())[first].name is None
    backup = await last_backup("music_assistant_player", first)
    data = await call("restore_backup", backup=backup, dry_run=True)
    assert not data["restored"] and data["changed"] == ["name"]
    assert (await configs())[first].name is None
    data = await call("restore_backup", backup=backup)
    assert data["restored"] and data["name"] == "Kitchen"
    await call("ma_update_player", id=first, name="")
    assert "No Music Assistant player" in await call(
        "ma_update_player", error=True, id="nope", name="x"
    )
    await call("ma_update_player", error=True, id=first)

    print("8. disable and enable a player; its Home Assistant settings survive")
    area = ar.async_get(hass).async_create("Conservatory")
    entity_id = entity(second)
    devices = dr.async_get(hass)
    devices.async_update_device(
        devices.async_get_device_by_identifier((DOMAIN, second), entry.entry_id).id,
        area_id=area.id,
        name_by_user="Mine",
    )
    er.async_get(hass).async_update_entity(entity_id, new_entity_id="media_player.mine")
    await wait_for("entity renamed", lambda: hass.states.get("media_player.mine"))
    data = await call("ma_update_player", id=second, enabled=False)
    assert data["removed_entity_id"] == "media_player.mine" and data["entity_id"] is None
    assert not hass.states.get("media_player.mine")
    assert (await players())[second]["enabled"] is False
    error = await call("ma_save_group", error=True, name="Both", members=[first, second])
    assert "is disabled" in error
    data = await call("ma_update_player", id=second, enabled=True)
    assert data["entity_id"] == "media_player.mine"
    restored = devices.async_get_device_by_identifier((DOMAIN, second), entry.entry_id)
    print("   area and name:", restored.area_id, restored.name_by_user)
    assert (restored.area_id, restored.name_by_user) == (area.id, "Mine")
    await wait_for("player is available again", lambda: mass.players.get(second).available)
    await wait_for("players can sync", lambda: mass.players.get(first).can_group_with)

    print("9. bad groups are refused, and nothing is left behind")
    for members in ([first], [first, first], [first, "nope"]):
        await call("ma_save_group", error=True, name="Both", members=members)
    await call("ma_save_group", error=True, members=[first, second])
    await call("ma_save_group", error=True, name=default_name, members=[first, second])
    assert "not a Music Assistant sync group" in await call(
        "ma_save_group", error=True, id=first, name="x"
    )
    assert "not a Music Assistant sync group" in await call(
        "ma_delete_group", error=True, id=first
    )
    real = mass.players.create_group_player

    async def leave_one_out(provider, name, members, dynamic=None):
        return await real(provider, name, members[:1], dynamic)

    mass.players.create_group_player = leave_one_out
    assert "left out" in await call(
        "ma_save_group", error=True, name="Both", members=[first, second]
    )
    mass.players.create_group_player = real
    options = mass.players.get(first).can_group_with, mass.players.get(second).can_group_with
    mass.players.get(first).can_group_with = {"other"}
    mass.players.get(second).can_group_with = set()
    assert "can't sync" in await call(
        "ma_save_group", error=True, name="Both", members=[first, second]
    )
    mass.players.get(first).can_group_with, mass.players.get(second).can_group_with = options
    assert set(await configs()) == {first, second}

    print("10. create, change, delete and restore a group")
    data = await call("ma_save_group", name="Both", members=[first, second])
    group = data["id"]
    assert data["created"] and data["members"] == [first, second] and entity(group)
    assert (await players())[group]["members"] == [first, second]
    assert "is a group" in await call(
        "ma_save_group", error=True, name="Nested", members=[first, group]
    )
    error = await call("ma_save_group", error=True, id=group, members=[first, "nope"])
    data = await call("ma_save_group", id=group, name="Downstairs")
    assert data["changed"] == ["name"] and data["members"] == [first, second]
    data = await call("ma_save_group", id=group, members=[second, first])
    assert not data["saved"]

    # a save that fails is undone
    save = mass.config.save_player_config
    calls = []

    async def save_wrong(player_id, values):
        calls.append(values)
        return await save(player_id, {"name": "Wrong"} if len(calls) == 1 else values)

    mass.config.save_player_config = save_wrong
    error = await call("ma_save_group", error=True, id=group, name="Upstairs")
    assert "previous settings were restored" in error and len(calls) == 2
    mass.config.save_player_config = save
    assert (await configs())[group].name == "Downstairs"

    data = await call("ma_delete_group", id=group)
    assert data["deleted"] and not entity(group) and group not in await configs()
    backup = await last_backup("music_assistant_group", group)
    data = await call("restore_backup", backup=backup, dry_run=True)
    assert not data["restored"] and data["created"]
    assert set(await configs()) == {first, second}
    data = await call("restore_backup", backup=backup)
    assert data["restored"] and data["created"] and data["name"] == "Downstairs"
    assert data["members"] == [first, second] and data["id"] != group
    await call("ma_delete_group", id=data["id"])
    assert set(await configs()) == {first, second}

    print("11. the tools go away when Music Assistant is not connected")
    old_api = api
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert music_tools(await get_api()) == []
    api = old_api
    assert "not connected" in await call("ma_list_players", error=True)
    assert "not connected" in await call("restore_backup", error=True, backup=backup)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert music_tools(await get_api()) == expected

    print("12. an announcement plays the user's own chime from Home Assistant")
    # As issue #38 asks: from an address to an automation, with these tools only
    async def serve(request):
        return web.Response(body=tone())

    async with website(serve, {}):
        for name in ("chime 1.wav", "voice.wav"):
            await call("add_sound", url="https://sounds.test/sound.wav", name=name)
    data = await call("list_sounds")
    assert data["ready"] and "play_announcement" in data["to_use_a_sound"], data
    chime, voice = (sound["url"] for sound in data["sounds"])
    assert chime.endswith("/local/sounds/chime%201.wav"), chime
    speaker = await wait_for("speaker is back", lambda: entity(first))
    await wait_for("speaker is available", lambda: mass.players.get(first).available)

    async def announce(**data):
        await hass.services.async_call(
            DOMAIN, "play_announcement", {"entity_id": speaker, "url": voice, **data}, blocking=True
        )

    # Home Assistant remembers the static files that it served
    def fetched():
        return {name for name, _ in RESPONSE_CACHE.keys()}

    assert not fetched() & {"sounds/chime 1.wav", "sounds/voice.wav"}
    await call(
        "save_config", kind="automation", key="washer",
        config_yaml=json.dumps({
            "alias": "Washer",
            "triggers": [{"trigger": "event", "event_type": "washer_done"}],
            "actions": [{
                "action": "music_assistant.play_announcement",
                "target": {"entity_id": speaker},
                "data": {"url": voice, "use_pre_announce": True, "pre_announce_url": chime},
            }],
        }),
    )
    hass.bus.async_fire("washer_done")
    await wait_for(
        "the server fetched the chime and the message",
        lambda: {"sounds/chime 1.wav", "sounds/voice.wav"} <= fetched(),
    )
    # Why the tool gives a plain address: this is refused
    try:
        await announce(use_pre_announce=True, pre_announce_url="media-source://media_source/local/chime.wav")
    except HomeAssistantError as err:
        print("   media-source refused:", err)
    else:
        raise AssertionError("Music Assistant now accepts media-source:// for a chime")


async def main() -> None:
    from music_assistant_models.errors import InsufficientPermissions

    with tempfile.TemporaryDirectory() as cfg:
        # A free port, so that this can run at the same time as tests/e2e_test.py
        with socket.create_server(("127.0.0.1", 0)) as sock:
            port = sock.getsockname()[1]
        Path(cfg, "configuration.yaml").write_text(
            f"homeassistant:\n  name: Test\n  internal_url: http://127.0.0.1:{port}\nllm:\nfrontend:\nautomation: !include automations.yaml\nscript: !include scripts.yaml\n"
            f"http:\n  server_host: 127.0.0.1\n  server_port: {port}\n"
        )
        for name in ("automations.yaml", "scripts.yaml"):
            Path(cfg, name).touch()
        shutil.copytree(
            HERE.parents[1] / "custom_components", Path(cfg, "custom_components")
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

    await tool_tests(hass, entry, first, second, entity, configs)

    assert await hass.config_entries.async_unload(entry.entry_id)
    print("   unloaded: ok")


asyncio.run(main())
