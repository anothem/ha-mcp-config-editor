"""Test of the settings screen, over HTTP as Home Assistant's frontend and an MCP client use it.

An assistant can open and submit any integration's options with Home Assistant's own
tools. These steps check that it can't do so here, while a person still can.
"""

import asyncio
import json
import os
import shutil
import socket
import tempfile

import aiohttp

from homeassistant import bootstrap, runner
from homeassistant.core import Context
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

DOMAIN = "mcp_config_editor"
FLOW = "/api/config/config_entries/options/flow"
PREFIX = f"{DOMAIN}__"
TOOLS = {
    "scripts_automations_scenes": {"save_config", "delete_config"},
    "dashboards": {
        "list_dashboards", "get_dashboard_config", "create_dashboard", "update_dashboard",
        "save_dashboard_config", "delete_dashboard",
    },
    "helpers": {"list_helpers", "save_helper", "delete_helper"},
    "backups": {"list_backups", "restore_backup"},
    # Not offered here, because Music Assistant isn't connected
    "music_assistant": set(),
    "marketplace": {"marketplace_search", "marketplace_check_code"},
    "discovered_devices": {"ignore_discovery"},
    "sounds": {"list_sounds", "add_sound", "delete_sound"},
}


async def start() -> tuple:
    cfg = tempfile.mkdtemp()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    shutil.copytree(os.path.join(root, "custom_components"), os.path.join(cfg, "custom_components"))
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    files = {
        "scripts.yaml": "", "automations.yaml": "", "scenes.yaml": "",
        "configuration.yaml": (
            f"http:\n  server_host: 127.0.0.1\n  server_port: {port}\n"
            "config:\nllm:\nlovelace:\ninput_boolean:\n"
            "script: !include scripts.yaml\nautomation: !include automations.yaml\n"
            "scene: !include scenes.yaml\n"
        ),
    }
    for name, text in files.items():
        with open(os.path.join(cfg, name), "w") as file:
            file.write(text)
    hass = await bootstrap.async_setup_hass(runner.RuntimeConfig(config_dir=cfg, skip_pip=True))
    assert hass is not None
    await hass.async_start()
    assert await async_setup_component(hass, "mcp_server", {})
    for domain, data in ((DOMAIN, {}), ("mcp_server", {"llm_hass_api": ["homeassistant"]})):
        flow = await hass.config_entries.flow.async_init(domain, context={"source": "user"})
        flow = await hass.config_entries.flow.async_configure(flow["flow_id"], data)
        assert flow["type"] == "create_entry", flow
    await hass.async_block_till_done()
    return hass, cfg, f"http://127.0.0.1:{port}"


async def main() -> None:
    hass, cfg, base = await start()
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    async def headers(group: str):
        user = await hass.auth.async_create_user(group, group_ids=[group])
        token = await hass.auth.async_create_refresh_token(user, client_id="http://client/")
        return user, {"Authorization": f"Bearer {hass.auth.async_create_access_token(token)}"}

    admin, admin_headers = await headers("system-admin")
    _, normal_headers = await headers("system-users")
    session = aiohttp.ClientSession(base, headers=admin_headers)

    async def mcp(method: str, params: dict) -> dict:
        """Send a request as an MCP client does."""
        accept = {"Accept": "application/json, text/event-stream"}
        request = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        async with session.post("/api/mcp", json=request, headers=accept) as response:
            assert response.status == 200, await response.text()
            return await response.json()

    async def offered() -> set[str]:
        tools = (await mcp("tools/list", {}))["result"]["tools"]
        return {t["name"].removeprefix(PREFIX) for t in tools if t["name"].startswith(PREFIX)}

    async def assistant(tool: str, args: dict) -> str:
        return json.dumps(await mcp("tools/call", {"name": tool, "arguments": args}))

    async def screen(path: str, data: dict, **kwargs) -> tuple[int, dict]:
        """Send a request as the settings screen does."""
        async with session.post(f"{FLOW}{path}", json=data, **kwargs) as response:
            return response.status, await response.json() if response.status == 200 else {}

    async def switch(**changes: bool) -> None:
        _, form = await screen("", {"handler": entry.entry_id})
        values = {field["name"]: field["default"] for field in form["data_schema"]}
        status, result = await screen(f"/{form['flow_id']}", {**values, **changes})
        assert status == 200 and result["type"] == "create_entry", result

    print("1. everything is on to start with")
    everything = set().union(*TOOLS.values()) | {"request_feature"}
    assert dict(entry.options) == {} and await offered() == everything, await offered()
    _, form = await screen("", {"handler": entry.entry_id})
    assert form["type"] == "form", form
    fields = {field["name"]: field for field in form["data_schema"]}
    assert list(fields) == list(TOOLS), fields
    assert all(f["default"] is True and f["selector"] == {"boolean": {}} for f in fields.values())
    with open(os.path.join(cfg, f"custom_components/{DOMAIN}/translations/en.json")) as file:
        texts = json.load(file)["options"]
    assert set(texts["step"]["init"]["data"]) == set(fields)
    assert set(texts["step"]["init"]["data_description"]) == set(fields)

    print("2. an assistant can't open the settings")
    short_id = f"{DOMAIN}:{entry.entry_id[-6:]}"
    answer = await assistant("config__start_flow", {"flow_type": "options", "entry_id": short_id})
    assert "only_in_settings" in answer and "abort" in answer, answer

    print("3. or submit the settings a person has open")
    off = dict.fromkeys(fields, False)
    answer = await assistant(
        "config__configure_flow",
        {"flow_id": f"{DOMAIN}:{form['flow_id'][-6:]}", "user_input": off},
    )
    assert "only_in_settings" in answer, answer
    assert dict(entry.options) == {} and await offered() == everything

    print("4. nor can anything else inside Home Assistant, or a user who isn't an admin")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert (result["type"], result["reason"]) == ("abort", "only_in_settings"), result
    status, _ = await screen("", {"handler": entry.entry_id}, headers=normal_headers)
    assert status in (401, 403), status
    assert dict(entry.options) == {}

    print("5. a person can, and each group turns off on its own, without a restart")
    context = llm.LLMContext(
        platform="mcp_server", context=Context(user_id=admin.id), language="en",
        assistant="conversation", device_id=None,
    )
    old_api = await llm.async_get_api(hass, "homeassistant", context)
    for group, names in TOOLS.items():
        await switch(**{group: False})
        assert await offered() == everything - names, group
        api = await llm.async_get_api(hass, "homeassistant", context)
        assert "turned off MCP Config Editor's tools for" in api.api_prompt
        # A client that still holds the tools from before gets nowhere
        for tool in (t for t in old_api.tools if t.name.removeprefix(PREFIX) in names):
            try:
                await tool.async_call(hass, llm.ToolInput(tool_name=tool.name, tool_args={}), context)
            except Exception as err:  # noqa: BLE001
                assert "are turned off in MCP Config Editor's settings" in str(err), (tool.name, err)
            else:
                raise AssertionError(f"{tool.name} still works")
        await switch(**{group: True})
        assert await offered() == everything, group

    print("6. Music Assistant's tools check their switch too")
    from custom_components.mcp_config_editor import llm as platform

    await switch(music_assistant=False)
    for tool in platform.MUSIC_TOOLS:
        try:
            await tool().async_call(hass, llm.ToolInput(tool_name=tool.name, tool_args={}), context)
        except Exception as err:  # noqa: BLE001
            assert "are turned off" in str(err), (tool.name, err)
        else:
            raise AssertionError(f"{tool.name} still works")
    answer = await assistant(f"{PREFIX}request_feature", {"title": "x", "details": "y"})
    assert "turned_off" in answer and "Music Assistant" in answer, answer
    await switch(music_assistant=True)

    print("7. a backup can't be used to change something that is turned off")
    helper = {"type": "input_boolean", "config_yaml": "name: Test\n"}
    await assistant(f"{PREFIX}save_helper", helper)
    await assistant(f"{PREFIX}delete_helper", {"type": "input_boolean", "id": "test"})
    script = {"kind": "script", "key": "test", "config_yaml": "sequence: []\n"}
    await assistant(f"{PREFIX}save_config", script)
    dashboard = {"url_path": "test-dash", "title": "Test"}
    await assistant(f"{PREFIX}create_dashboard", dashboard)
    await assistant(f"{PREFIX}delete_dashboard", {"url_path": "test-dash"})
    folder = os.path.join(cfg, "mcp_config_editor_backups")
    with open(os.path.join(folder, "ma_player_x-20261228-100000-000.yaml"), "w") as file:
        file.write("player_id: x\nname: X\nenabled: true\n")
    backups = {
        "helpers": "helper_", "scripts_automations_scenes": "scripts-",
        "dashboards": "dashboard_", "music_assistant": "ma_player_",
    }
    for group, start_of_name in backups.items():
        name = next(n for n in sorted(os.listdir(folder)) if n.startswith(start_of_name))
        listed = await assistant(f"{PREFIX}list_backups", {})
        assert name in listed, (name, listed)
        await switch(**{group: False})
        assert name not in await assistant(f"{PREFIX}list_backups", {}), group
        for dry_run in (True, False):
            answer = await assistant(f"{PREFIX}restore_backup", {"backup": name, "dry_run": dry_run})
            assert "are turned off" in answer, answer
        await switch(**{group: True})
    assert hass.states.get("input_boolean.test") is None

    print("8. everything can be off, and the choice survives a reload")
    await switch(**off)
    assert await offered() == {"request_feature"}
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert dict(entry.options) == off and await offered() == {"request_feature"}

    await session.close()
    await hass.async_stop(force=True)
    print("ALL SETTINGS TESTS PASSED")


asyncio.run(main())
