"""Test of adding, using and deleting sounds, with a real website, Home Assistant and /local."""

import asyncio
import os
from pathlib import Path
import shutil
import socket
import tempfile
from unittest.mock import patch

import aiohttp
from aiohttp import web
from sound_website import DOWNLOAD, tone, website

from homeassistant import bootstrap, runner
from homeassistant.core import Context
from homeassistant.helpers import llm

DOMAIN = "mcp_config_editor"
ROOT = Path(__file__).resolve().parent.parent
WAV = tone()
MP3 = b"ID3\x04\0\0\0\0\0\0" + b"\xff\xfb\x90\0" * 100
FILES = {
    "washer.wav": WAV,
    "dryer.mp3": MP3,
    "plain.mp3": MP3[10:],
    "chime.ogg": b"OggS" + bytes(50),
    "chime.flac": b"fLaC" + bytes(50),
    "page.mp3": b"<html><script>alert(1)</script></html>",
    "picture.mp3": b"\xff\xd8\xff\xe0" + bytes(50),
    "empty.mp3": b"",
    "limit.wav": WAV + bytes(5 * 1024 * 1024 - len(WAV)),
}
seen: list[str] = []


async def serve(request: web.Request) -> web.StreamResponse:
    path = request.match_info["path"]
    seen.append(path)
    redirects = {
        "to-file": "/washer.wav", "to-http": "http://sounds.test/washer.wav",
        "to-router": "https://router.test/washer.wav", "to-ip": "https://192.168.1.1/washer.wav",
        "to-port": "https://sounds.test:8123/washer.wav", "loop": "/loop", "to-nowhere": "",
    }
    if path in redirects:
        return web.Response(status=302, headers={"Location": redirects[path]})
    if path == "endless.wav":  # no Content-Length, so the limit must count
        response = web.StreamResponse()
        await response.prepare(request)
        try:
            for _ in range(200):
                await response.write(WAV + bytes(100_000))
        except ConnectionError:
            pass
        return response
    if path == "slow.wav":
        await asyncio.sleep(5)
    return web.Response(body=FILES[path]) if path in FILES else web.Response(status=404)


async def main() -> None:
    cfg = tempfile.mkdtemp()
    shutil.copytree(ROOT / "custom_components", Path(cfg, "custom_components"))
    with socket.create_server(("127.0.0.1", 0)) as sock:
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    for name in ("scripts.yaml", "automations.yaml"):
        Path(cfg, name).touch()
    Path(cfg, "configuration.yaml").write_text(
        f"homeassistant:\n  internal_url: {base}\n"
        f"http:\n  server_host: 127.0.0.1\n  server_port: {port}\n"
        "frontend:\nllm:\nscript: !include scripts.yaml\nautomation: !include automations.yaml\n"
    )
    hass = await bootstrap.async_setup_hass(runner.RuntimeConfig(config_dir=cfg, skip_pip=True))
    assert hass is not None
    await hass.async_start()
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    await hass.config_entries.flow.async_configure(flow["flow_id"], {})
    await hass.async_block_till_done()

    async def get_api(group: str):
        user = await hass.auth.async_create_user(group, group_ids=[group])
        return await llm.async_get_api(hass, "homeassistant", llm.LLMContext(
            platform="mcp_server", context=Context(user_id=user.id), language="en",
            assistant="conversation", device_id=None,
        ))

    api = await get_api("system-admin")
    tools = {t.name.removeprefix(f"{DOMAIN}__"): t for t in api.tools}

    async def call(tool: str, error: str | None = None, **args):
        result = await api.async_call_tool(llm.ToolInput(tool_name=f"{DOMAIN}__{tool}", tool_args=args))
        print("  ", tool, args, "->", str(result.data)[:300])
        assert bool(result.error) is (error is not None), result.data
        if error is None:
            return result.data
        assert error in result.data["error"], result.data
        return None

    www = Path(cfg, "www")
    folder = www / "sounds"

    def on_disk() -> set[str]:
        return {p.name for p in folder.iterdir()} if folder.exists() else set()

    names = {
        "router.test": "192.168.1.1", "loopback.test": "127.0.0.1", "meta.test": "169.254.169.254",
        "ipv6.test": "fd00::1", "mapped.test": "::ffff:10.0.0.1", "nat64.test": "64:ff9b::c0a8:101",
        # One good address doesn't make up for a bad one
        "mixed.test": ["127.0.0.77", "10.0.0.1"],
    }
    async with website(serve, names), aiohttp.ClientSession(base) as browser:
        async def fetch(path: str) -> tuple[int, str, bytes]:
            async with browser.get(path) as response:
                return response.status, response.content_type, await response.read()

        print("1. nothing is made until a sound is saved")
        add, delete = tools["add_sound"].annotations, tools["delete_sound"].annotations
        assert not add.read_only and add.open_world and add.destructive
        assert not delete.read_only and delete.destructive
        if www.exists():
            www.rmdir()  # The Marketplace makes it, empty
        assert (await call("list_sounds"))["sounds"] == [] and not www.exists()
        await call("add_sound", "status 404", url="https://sounds.test/none.mp3", name="a.mp3")
        assert not www.exists()

        # Files that were there aren't served sooner than Home Assistant would
        www.mkdir()
        (www / "card.js").touch()
        data = await call("add_sound", url="https://sounds.test/washer.wav", name="washer.wav")
        assert "restart" in data["problems"][0], data
        assert (await fetch("/local/card.js"))[0] == 404 == (await fetch("/local/sounds/washer.wav"))[0]
        shutil.rmtree(www)

        print("2. the first sound works straight away, without a restart or login")
        data = await call("add_sound", url="https://sounds.test/washer.wav", name="washer.wav")
        assert data["added"] and "problems" not in data, data
        assert data["url"] == f"{base}/local/sounds/washer.wav", data
        status, kind, body = await fetch("/local/sounds/washer.wav")
        assert status == 200 and kind.startswith("audio/") and body == WAV, (status, kind)
        listed = await call("list_sounds")
        assert listed["ready"] and [s["file"] for s in listed["sounds"]] == ["washer.wav"]
        assert (await fetch("/"))[0] == 200  # the frontend still answers

        print("3. every type, and a redirect")
        for source, name in (
            ("dryer.mp3", "Dryer chime.mp3"), ("plain.mp3", "plain.mp3"), ("chime.ogg", "chime.ogg"),
            ("chime.flac", "chime.flac"), ("to-file", "moved.wav"), ("limit.wav", "limit.wav"),
        ):
            await call("add_sound", url=f"https://sounds.test/{source}", name=name)
        assert (await fetch("/local/sounds/Dryer%20chime.mp3"))[1:] == ("audio/mpeg", MP3)
        saved = on_disk()

        print("4. addresses in the home network are refused, also after a redirect")
        seen.clear()
        for name in names:
            await call("add_sound", "private or local", url=f"https://{name}/washer.wav", name="x.wav")
        for url in ("https://192.168.1.1/a.wav", "https://[::1]/a.wav", "https://127.0.0.77/a.wav"):
            await call("add_sound", "not an IP address", url=url, name="x.wav")
        await call("add_sound", "https://", url="http://sounds.test/washer.wav", name="x.wav")
        await call("add_sound", "https://", url="file:///etc/passwd", name="x.wav")
        await call("add_sound", "https://", url="washer.wav", name="x.wav")
        await call("add_sound", "port", url="https://sounds.test:8123/washer.wav", name="x.wav")
        await call("add_sound", "password", url="https://me:pw@sounds.test/washer.wav", name="x.wav")
        assert seen == [], seen
        await call("add_sound", "private or local", url="https://sounds.test/to-router", name="x.wav")
        await call("add_sound", "not an IP address", url="https://sounds.test/to-ip", name="x.wav")
        await call("add_sound", "https://", url="https://sounds.test/to-http", name="x.wav")
        await call("add_sound", "port", url="https://sounds.test/to-port", name="x.wav")
        await call("add_sound", "too many", url="https://sounds.test/loop", name="x.wav")
        await call("add_sound", "too many", url="https://sounds.test/to-nowhere", name="x.wav")
        assert "washer.wav" not in seen, seen
        await call("add_sound", "download failed", url="https://unknown.test/a.wav", name="x.wav")

        print("5. only audio, with the right name, and not too large or slow")
        for source in ("page.mp3", "picture.mp3", "empty.mp3"):
            await call("add_sound", "isn't MP3", url=f"https://sounds.test/{source}", name="x.mp3")
        await call("add_sound", "must end in .wav", url="https://sounds.test/washer.wav", name="x.mp3")
        await call("add_sound", "larger than 5 MB", url="https://sounds.test/endless.wav", name="x.wav")
        with patch(f"{DOWNLOAD}._TIMEOUT", 0.3):
            await call("add_sound", "too long", url="https://sounds.test/slow.wav", name="x.wav")
        for name in (
            "../x.wav", "a/x.wav", "/etc/x.wav", "..\\x.wav", ".x.wav", "x.html", "x.wav.html", "x",
            "x.WAV", "é.wav", "x\n.wav", "x.wav\n", "", "a" * 100 + ".wav",
        ):
            await call("add_sound", "plain file name", url="https://sounds.test/washer.wav", name=name)
        assert on_disk() == saved, on_disk() ^ saved

        print("6. replacing needs overwrite, and keeps a copy")
        await call("add_sound", "already", url="https://sounds.test/to-file", name="washer.wav")
        FILES["washer.wav"] = tone(0.5)
        data = await call("add_sound", url="https://sounds.test/washer.wav", name="washer.wav", overwrite=True)
        assert Path(cfg, data["replaced_backup"]).read_bytes() == WAV, data
        assert (await fetch("/local/sounds/washer.wav"))[2] == FILES["washer.wav"]
        listed = await call("list_backups")
        assert "washer" not in str(listed), listed

        print("7. a sound in use isn't deleted")
        uses = {
            "on": "alias: Dry\ntriggers: []\nactions:\n  - action: test.x\n    data: {url: 'http://ha/local/sounds/Dryer%20chime.mp3'}\n",
            "tpl": "alias: Template\ntriggers: []\nactions:\n  - variables: {file: \"{{ 'Dryer chime.mp3' }}\"}\n",
        }
        for key, config in uses.items():
            await call("save_config", kind="automation", key=key, config_yaml=config)
        await call("save_config", kind="script", key="chime", config_yaml="alias: C\nsequence:\n  - action: test.x\n    data: {url: /local/sounds/Dryer chime.mp3}\n")
        await call("delete_sound", "automation.dry, automation.template, script.chime", name="Dryer chime.mp3")
        # The end of a longer name isn't a use
        await call("add_sound", url="https://sounds.test/dryer.mp3", name="chime.mp3")
        await call("delete_sound", name="chime.mp3")
        # One that is disabled is only in the file
        from homeassistant.helpers import entity_registry as er

        er.async_get(hass).async_update_entity("automation.dry", disabled_by=er.RegistryEntryDisabler.USER)
        await hass.async_block_till_done()
        await call("delete_config", kind="automation", key="tpl")
        await call("delete_config", kind="script", key="chime")
        await call("delete_sound", "automation 'Dry'", name="Dryer chime.mp3")
        assert "Dryer chime.mp3" in on_disk()

        print("8. delete, and put the copy back")
        await call("delete_config", kind="automation", key="on")
        data = await call("delete_sound", name="Dryer chime.mp3")
        assert "Dryer chime.mp3" not in on_disk() and Path(cfg, data["backup"]).read_bytes() == MP3
        for name in ("Dryer chime.mp3", "../../configuration.yaml", ""):
            await call("delete_sound", "no sound", name=name)
        assert Path(cfg, "configuration.yaml").exists()

        print("9. limits on the folder")
        sounds = f"custom_components.{DOMAIN}.sounds"
        with patch(f"{sounds}._MAX_SOUNDS", len(on_disk())):
            await call("add_sound", "already", url="https://sounds.test/washer.wav", name="new.wav")
        with patch(f"{sounds}._MAX_TOTAL", 5 * 1024 * 1024 + 1000):
            await call("add_sound", "more than", url="https://sounds.test/washer.wav", name="new.wav")

        print("10. links are never followed")
        outside = Path(cfg, "outside")
        outside.mkdir()
        (outside / "mine.wav").write_bytes(b"mine")
        (folder / "link.wav").symlink_to(outside / "mine.wav")
        await call("add_sound", "isn't a plain file", url="https://sounds.test/washer.wav", name="link.wav", overwrite=True)
        await call("delete_sound", "no sound", name="link.wav")
        folder.rename(www / "real")
        folder.symlink_to(outside)
        await call("add_sound", "link to another", url="https://sounds.test/washer.wav", name="new.wav")
        await call("delete_sound", "link to another", name="mine.wav")
        assert os.listdir(outside) == ["mine.wav"] and (outside / "mine.wav").read_bytes() == b"mine"
        folder.unlink()
        (www / "real").rename(folder)
        assert not [n for n in on_disk() if n.endswith(".tmp")]

        print("11. admins only, and the switch turns it off")
        user = await hass.auth.async_create_user("user", group_ids=["system-users"])
        context = llm.LLMContext(platform="mcp_server", context=Context(user_id=user.id), language="en", assistant="conversation", device_id=None)
        entry = hass.config_entries.async_entries(DOMAIN)[0]
        args = {"add_sound": {"url": "https://sounds.test/washer.wav", "name": "new.wav"}, "delete_sound": {"name": "moved.wav"}, "list_sounds": {}}

        async def refused(llm_context) -> None:
            for name, tool_args in args.items():
                try:
                    await tools[name].async_call(hass, llm.ToolInput(tool_name=name, tool_args=tool_args), llm_context)
                except Exception as err:  # noqa: BLE001
                    print("  ", name, "refused:", err)
                else:
                    raise AssertionError(f"{name} wasn't refused")

        await refused(context)
        hass.config_entries.async_update_entry(entry, options={"sounds": False})
        await refused(api.llm_context)
        assert "new.wav" not in on_disk() and "moved.wav" in on_disk()

    from custom_components.mcp_config_editor.download import is_public

    print("12. which addresses count as public")
    for ip in ("8.8.8.8", "2606:4700::1111", "::ffff:8.8.8.8"):
        assert is_public(ip), ip
    for ip in (
        "127.0.0.1", "127.0.0.77", "10.0.0.1", "172.16.0.1", "192.168.1.1", "100.64.0.1", "169.254.169.254",
        "0.0.0.0", "224.0.0.1", "255.255.255.255", "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "fec0::1",
        "ff0e::1", "::ffff:127.0.0.1", "::127.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::", "localhost", "",
    ):
        assert not is_public(ip), ip
    await hass.async_stop(force=True)
    print("ALL SOUND TESTS PASSED")


asyncio.run(main())
