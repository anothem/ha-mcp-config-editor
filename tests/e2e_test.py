"""End-to-end test of MCP Config Editor against a real Home Assistant core."""

import asyncio
import os
import shutil
import tempfile

from homeassistant.core import Context
from homeassistant.helpers import llm


async def main() -> None:
    cfg = tempfile.mkdtemp()
    shutil.copytree(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "custom_components"),
        os.path.join(cfg, "custom_components"),
    )
    for name in ("scripts.yaml", "automations.yaml", "scenes.yaml"):
        open(os.path.join(cfg, name), "w").close()

    with open(os.path.join(cfg, "configuration.yaml"), "w") as f:
        f.write(
            "homeassistant:\n  name: Test\n  time_zone: Europe/London\n"
            "llm:\n"
            "script: !include scripts.yaml\n"
            "automation: !include automations.yaml\n"
            "scene: !include scenes.yaml\n"
            "input_boolean:\n  test_switch:\n    name: Test switch\n"
        )
    from homeassistant import bootstrap, runner

    hass = await bootstrap.async_setup_hass(
        runner.RuntimeConfig(config_dir=cfg, skip_pip=True)
    )
    assert hass is not None
    await hass.async_start()
    await hass.async_block_till_done()
    for domain in ("llm", "input_boolean", "script", "automation", "scene"):
        assert domain in hass.config.components, domain

    # Set up our integration through a config flow, as the user would
    result = await hass.config_entries.flow.async_init(
        "mcp_config_editor", context={"source": "user"}
    )
    print("flow step:", result["type"], result.get("step_id"))
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    print("flow result:", result["type"], result.get("title"))
    await hass.async_block_till_done()

    admin = await hass.auth.async_create_user("Admin", group_ids=["system-admin"])
    normal = await hass.auth.async_create_user("Normal", group_ids=["system-users"])

    def ctx(user):
        return llm.LLMContext(
            platform="mcp_server",
            context=Context(user_id=user.id),
            language="en",
            assistant="conversation",
            device_id=None,
        )

    api = await llm.async_get_api(hass, "homeassistant", ctx(admin))
    names = [t.name for t in api.tools if t.name.startswith("mcp_config_editor")]
    print("tools:", names)
    assert names == ["mcp_config_editor__save_config", "mcp_config_editor__delete_config"]

    # Non-admin cannot get the API at all
    try:
        await llm.async_get_api(hass, "homeassistant", ctx(normal))
        print("FAIL: non-admin got API")
    except Exception as err:  # noqa: BLE001
        print("non-admin blocked:", type(err).__name__)

    # Assist API should not include our tools
    assist = await llm.async_get_api(hass, "assist", ctx(admin))
    assert not [t for t in assist.tools if t.name.startswith("mcp_config_editor")]
    print("assist api clean: ok")

    async def call(name, args):
        r = await api.async_call_tool(llm.ToolInput(tool_name=name, tool_args=args))
        print(f"  {name} {args.get('kind')}/{args.get('key')} ->", r.error, r.data)
        return r

    script_yaml = """
alias: Kitchen Radio 2
icon: mdi:radio
mode: single
sequence:
  - action: input_boolean.turn_on
    target:
      entity_id: input_boolean.test_switch
"""
    print("1. dry run valid script")
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "kitchen_radio_2", "config_yaml": script_yaml, "dry_run": True})
    assert not r.error and r.data["saved"] is False
    assert hass.states.get("script.kitchen_radio_2") is None

    print("2. save script")
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "kitchen_radio_2", "config_yaml": script_yaml})
    assert not r.error and r.data["created"] and r.data["entity_id"] == "script.kitchen_radio_2"
    await hass.services.async_call("script", "kitchen_radio_2", blocking=True)
    assert hass.states.get("input_boolean.test_switch").state == "on"
    print("   script ran, switch on: ok")

    print("3. invalid script rejected (unknown key), file unchanged")
    before = open(os.path.join(cfg, "scripts.yaml")).read()
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "bad", "config_yaml": "alias: Bad\nsequence: 12\n"})
    assert r.error
    assert open(os.path.join(cfg, "scripts.yaml")).read() == before

    print("4. bad script key rejected")
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "Bad Key!", "config_yaml": script_yaml})
    assert r.error

    print("5. update script")
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "kitchen_radio_2", "config_yaml": script_yaml.replace("Kitchen Radio 2", "Kitchen Radio Two")})
    assert not r.error and not r.data["created"]
    assert hass.states.get("script.kitchen_radio_2").name == "Kitchen Radio Two"

    print("6. save that cannot load is rolled back")
    # Stop configuration.yaml including scripts.yaml, so a saved script validates
    # and is written, but is missing after the reload. The tool must restore the
    # previous scripts.yaml, reload it and report an error.
    conf_path = os.path.join(cfg, "configuration.yaml")
    conf = open(conf_path).read()
    open(conf_path, "w").write(conf.replace("script: !include scripts.yaml", "script: {}"))
    before = open(os.path.join(cfg, "scripts.yaml")).read()
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "cannot_load", "config_yaml": "alias: Cannot load\nsequence: []\n"})
    assert r.error and "restored" in r.data["error"], r.data
    assert open(os.path.join(cfg, "scripts.yaml")).read() == before
    open(conf_path, "w").write(conf)
    await hass.services.async_call("script", "reload", blocking=True)
    assert hass.states.get("script.kitchen_radio_2") is not None
    assert hass.states.get("script.cannot_load") is None
    print("   file restored, existing script back after reload: ok")

    print("7. save automation")
    auto_yaml = """
alias: Test automation
triggers:
  - trigger: state
    entity_id: input_boolean.test_switch
    to: "off"
actions:
  - action: script.kitchen_radio_2
mode: single
"""
    r = await call("mcp_config_editor__save_config", {"kind": "automation", "key": "test_auto_1", "config_yaml": auto_yaml})
    assert not r.error and r.data["state"] == "on", r.data
    await hass.services.async_call("input_boolean", "turn_off", {"entity_id": "input_boolean.test_switch"}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get("input_boolean.test_switch").state == "on"
    print("   automation fired and ran script: ok")

    print("8. invalid automation rejected")
    r = await call("mcp_config_editor__save_config", {"kind": "automation", "key": "test_auto_2", "config_yaml": "alias: x\ntriggers: []\nactions:\n  - action: 5\n"})
    assert r.error

    print("9. save scene")
    r = await call("mcp_config_editor__save_config", {"kind": "scene", "key": "test_scene", "config_yaml": "name: Test scene\nentities:\n  input_boolean.test_switch: 'off'\n"})
    assert not r.error and r.data["entity_id"], r.data

    print("10. delete automation and script and scene")
    r = await call("mcp_config_editor__delete_config", {"kind": "automation", "key": "test_auto_1"})
    assert not r.error and hass.states.get("automation.test_automation") is None
    r = await call("mcp_config_editor__delete_config", {"kind": "script", "key": "kitchen_radio_2"})
    assert not r.error and hass.states.get("script.kitchen_radio_2") is None
    r = await call("mcp_config_editor__delete_config", {"kind": "scene", "key": "test_scene"})
    assert not r.error
    r = await call("mcp_config_editor__delete_config", {"kind": "scene", "key": "missing"})
    assert r.error

    print("11. invalid YAML text")
    r = await call("mcp_config_editor__save_config", {"kind": "script", "key": "x", "config_yaml": "alias: [unclosed"})
    assert r.error

    print("11b. !include and !env_var refused, nothing leaked into files")
    secret_path = os.path.join(cfg, "secret_test.yaml")
    with open(secret_path, "w") as f:
        f.write("token: TOP_SECRET_FROM_FILE\n")
    os.environ["MCE_E2E_SECRET"] = "TOP_SECRET_FROM_ENV"
    before = open(os.path.join(cfg, "scripts.yaml")).read()
    for tag in (f"!include {secret_path}", "!include secret_test.yaml", "!env_var MCE_E2E_SECRET"):
        for dry_run in (True, False):
            r = await call("mcp_config_editor__save_config", {
                "kind": "script", "key": "leak", "dry_run": dry_run,
                "config_yaml": f"alias: Leak\nvariables:\n  x: {tag}\nsequence: []\n",
            })
            assert r.error and "not allowed" in r.data["error"], r.data
            assert "TOP_SECRET" not in str(r.data)
    assert open(os.path.join(cfg, "scripts.yaml")).read() == before
    assert hass.states.get("script.leak") is None

    print("11c. webhook triggers open to the internet refused")
    before = open(os.path.join(cfg, "automations.yaml")).read()
    public_hook = (
        "alias: Public hook\ntriggers:\n  - trigger: webhook\n    webhook_id: abc\n"
        "    local_only: false\nactions: []\n"
    )
    for dry_run in (True, False):
        r = await call("mcp_config_editor__save_config", {"kind": "automation", "key": "hook", "config_yaml": public_hook, "dry_run": dry_run})
        assert r.error and "local_only" in r.data["error"], r.data
    r = await call("mcp_config_editor__save_config", {
        "kind": "script", "key": "hook_wait",
        "config_yaml": "alias: Wait\nsequence:\n  - wait_for_trigger:\n      - trigger: webhook\n        webhook_id: abc\n        local_only: false\n",
    })
    assert r.error and "local_only" in r.data["error"], r.data
    assert open(os.path.join(cfg, "automations.yaml")).read() == before

    print("files:")
    for name in ("scripts.yaml", "automations.yaml", "scenes.yaml"):
        print(f"--- {name}\n{open(os.path.join(cfg, name)).read()}")
    print("backups:", sorted(os.listdir(os.path.join(cfg, "mcp_config_editor_backups"))))

    print("12. unload entry removes tools")
    entry = hass.config_entries.async_entries("mcp_config_editor")[0]
    await hass.config_entries.async_unload(entry.entry_id)
    api2 = await llm.async_get_api(hass, "homeassistant", ctx(admin))
    assert not [t for t in api2.tools if t.name.startswith("mcp_config_editor")]
    print("   tools gone after unload: ok")

    await hass.async_stop()
    print("ALL TESTS PASSED")


asyncio.run(main())
