# MCP Config Editor for Home Assistant

Lets an AI agent connected through Home Assistant's **official [Model Context Protocol Server](https://www.home-assistant.io/integrations/mcp_server/)** create, update and delete **scripts, automations and scenes**.

As of Home Assistant 2026.12, the official MCP Server can read scripts, automations and scenes and run them, but it can't write them. This integration fills that gap without adding a new server, endpoint or credential.

## How it works
The integration provides an LLM tools platform. Home Assistant's built-in `llm` integration discovers it and adds two tools to the admin-only **"Home Assistant"** tool set that the MCP Server exposes:

| Tool | What it does |
|---|---|
| `mcp_config_editor__save_config` | Create or replace a script, automation or scene. Optional `dry_run` only validates. |
| `mcp_config_editor__delete_config` | Delete a script, automation or scene. |

## Security model
- **No new attack surface.** There's no extra endpoint, URL or token. The tools are reached only through the official MCP Server and its normal Home Assistant OAuth login.
- **Admins only.** The tools are offered only in the "Home Assistant" tool set, which Home Assistant itself restricts to administrator accounts. Each tool also re-checks that the caller is an admin. They're never offered to the voice-assistant ("Device control") tool set.
- **No file or environment access.** `config_yaml` must be plain YAML. Home Assistant tags such as `!include`, `!env_var`, `!secret` and `!input` are refused, so the agent can't read files (like `.storage/auth` or `secrets.yaml`) or environment variables (like `SUPERVISOR_TOKEN`) into your configuration.
- **No public webhooks.** Webhook triggers with `local_only: false` are refused, in automations and in scripts' `wait_for_trigger`, so the agent can't create an internet-reachable URL whose id is the only credential.
- **Off switch.** The tools exist only while the integration is loaded. Disable or remove it and they disappear.

## Safety
- **Validated first**, with the same validators Home Assistant's UI editors use. Invalid configuration is rejected before anything is written.
- **Backed up.** Before each write, `scripts.yaml`, `automations.yaml` or `scenes.yaml` is copied to `/config/mcp_config_editor_backups/`. The last 30 copies of each file are kept.
- **Rolled back on failure.** Files are written atomically and reloaded. If the reload fails, or the entity ends up missing or unavailable, the previous file is restored automatically.

## Requirements
- Home Assistant 2026.12 or later
- The Model Context Protocol Server integration, set to expose the "Home Assistant" tool set (or "Expose all AI tools")
- The default `configuration.yaml` includes: `script: !include scripts.yaml`, `automation: !include automations.yaml`, `scene: !include scenes.yaml`

## Install
**Marketplace (recommended, Home Assistant 2026.11+):** Settings → **Marketplace** → **Add from link** → `anothem/ha-mcp-config-editor` (type: Integration). Open **MCP Config Editor**, select **Install**, then restart Home Assistant.

**HACS (older Home Assistant versions):** HACS → ⋮ → **Custom repositories** → add `https://github.com/anothem/ha-mcp-config-editor` as an **Integration**. Download it, then restart.

**Manual:** copy `custom_components/mcp_config_editor` into `/config/custom_components/`, then restart Home Assistant.

Then go to **Settings → Devices & services → Add integration → MCP Config Editor** and press **Submit**. Reconnect your AI client (or start a new chat) so it picks up the new tools.

## Development
See [CLAUDE.md](CLAUDE.md) for design notes. Tests run against a real Home Assistant core:

```
uv python install 3.14
uv venv --python 3.14 .venv
uv pip install --python .venv -r requirements-test.txt
.venv/bin/python -W ignore tests/e2e_test.py   # ends with "ALL TESTS PASSED"
```

## Licence
MIT
