# CLAUDE.md: MCP Config Editor (Home Assistant custom integration)

## What this is
A Home Assistant custom integration (working name was "Claude Builder") that lets an AI agent connected through Home Assistant's **official MCP Server** integration create, update and delete **scripts, automations and scenes**. The official MCP Server in HA 2026.12 can read these and run them, but has no tools to write them.

It works by providing an `llm.py` **LLM tools platform**. The built-in `llm` integration discovers it and merges its tools into the admin-only `homeassistant` LLM API (`LLM_API_HOME_ASSISTANT`), which the MCP Server exposes at `/api/mcp` behind HA's normal OAuth login.

## Scope of this project
This project is **only the integration's code**. Don't use the Home Assistant MCP tools (or anything else) to read or change the owner's own Home Assistant from here, not even to check an install or update. The owner keeps their own setup in a separate project. Test against the throwaway HA core that `tests/e2e_test.py` boots.

## Rule: user-visible docs are part of every feature
A feature isn't done until everything users see describes it, **in the same PR as the code**. The same goes for changed or removed behaviour. Go through all of these, and say in the PR what you updated or why nothing was needed:
1. **`README.md`** (the GitHub page *and* the Marketplace page): the intro, the feature cards, the tool table and the notes under it, "Safe by design", "Using it safely", "Things to ask" and the FAQ. Adding a row to the tool table is not enough.
2. **Images** in `docs/assets/` (`hero.svg`, `how-it-works.svg`, `safety.svg`), with their `<desc>` and the alt text in the README. Render them and look: text can overflow.
3. **The setup dialog** in `translations/en.json`.
4. **The GitHub repo description**, which is the Marketplace subtitle. It's a repo setting, not a file, so suggest new wording to the owner.
5. **Release notes**, when releasing.

`tests/test_docs.py` (in CI) fails if a tool is missing from the table, or a tool module isn't covered by the intro and cards, the examples, the diagram and the setup dialog. A new tool module needs a line in its `TOPICS`. It can't judge whether the text is right or complete, so still read it through.

**The Marketplace shows the README of the latest release** (or of the installed version), not of `main`. So merge the docs before tagging a release, and a docs fix only reaches the Marketplace with the next release.

## Design decisions (and why)
- **Not a separate MCP server.** The unofficial `ha-mcp` app was rejected because, via Nabu Casa, its webhook URL is the only credential. This integration adds no endpoint, URL or token.
- **Tools offered only for `api_id == "homeassistant"`.** That API has `requires_admin=True` in core. Each tool also re-checks `user.is_admin` as defence in depth. Never offered to the `assist` API.
- **Gated on a loaded config entry** (`hass.config_entries.async_loaded_entries(DOMAIN)`), so disabling or removing the integration removes the tools.
- **Switches for groups of tools** (issue #13, `access.py`) are in the integration's options, and only a person can change them. Core's `config__start_flow` and `config__configure_flow` tools let an assistant submit any integration's options, so the options flow only runs for a request to the address the settings screen uses (`current_request`, path `/api/config/config_entries/options/flow`). Tool calls come in at `/api/mcp` or without a request, and anything unknown is refused. That replaced the first idea, a lock in `configuration.yaml`. Every tool calls `require_access` with its group, because a client can hold on to old tools; restoring or listing a backup also needs the group of what is in it. Missing options mean on. `request_feature` has no group and returns what is turned off. Backups and the notices after an install don't depend on the switches. A new tool needs a group: an existing one, or a new one in `GROUPS`, `translations/en.json` and the README.
- **Mirrors core's config editor** (`homeassistant/components/config/{view,script,automation,scene}.py`): validate with the same validators (`script.config.async_validate_config_item`, `automation.config.async_validate_config_item`, scene `PLATFORM_SCHEMA`), then `load_yaml`, modify, `dump`, `write_utf8_file_atomic`, then reload. Key ordering matches the editors.
- **Extra safety over core:** back up the file to `/config/mcp_config_editor_backups/` before every write (keeps 30 per file). After reload, if the reload failed or the entity is missing or `unavailable`, restore the backup and reload again.
- **`config_yaml` is parsed with plain PyYAML (`safety.py`), never HA's `parse_yaml`.** HA's loader resolves `!include`/`!env_var` at parse time, which let an agent read any file (e.g. `.storage/auth`) or env var (`SUPERVISOR_TOKEN`) into `scripts.yaml`. Unit tests: `tests/test_safety.py`.
- **`save_config` with `dry_run` returns a unified diff** of the one entry (`llm._preview`), after the same validation and webhook checks as a save. Only that entry is diffed, so a preview never shows the rest of the file; a `note` says when saving would also reformat the file and drop comments.
- **Restoring backups** (`restore_backup`): the name is only matched against the listed files (exact `<base>-<stamp>.yaml`, no symlinks), never used as a path. A script/automation/scene backup is the whole file and is put back byte for byte, but every entry that differs from the current file must first pass the same validation and webhook checks as a save. Entities already broken before the restore don't count as a failure. Dashboard backups with settings can recreate a deleted dashboard.
- **Helpers (issue #5) go through HA's own storage collections**, found the same way as the dashboards one (`common.storage_collection`). Types: `input_boolean`, `input_button`, `input_datetime`, `input_number`, `input_select`, `input_text`, `counter`, `timer`. `schedule` is left out because its times need care in YAML (`8:00` parses as a number). Validated with the collection's own schema, then the entity is checked and the change undone if it fails. YAML helpers are listed but refused. HA makes the id from the name, so a deleted helper is restored by creating it with its id as the name and then renaming it; that also brings back its registry entry (entity id and so on).
- **Webhook triggers with `local_only: false` are refused**, checked before and after validation (after covers blueprint substitution). Otherwise the agent could recreate the URL-as-credential problem this integration exists to avoid.
- **Config is passed as a YAML string** (`config_yaml`) rather than a nested object, for a simple, robust JSON schema.
- **Tool names are prefixed `mcp_config_editor__`.** Core warns about unprefixed tools from 2027.3. Each tool sets `integration = DOMAIN`, as required by 2027.10. Tools return `ToolResult`; returning a plain dict is deprecated.
- **Dashboards (issue #4) go through HA's own lovelace objects**, not files: `hass.data[LOVELACE_DATA].dashboards[url_path]` (`LovelaceStorage.async_save`, which fires `lovelace_updated`) and the `DashboardsCollection` (create/delete, which registers/removes the sidebar panel). HA keeps no reference to the collection except in its websocket commands, so `common.storage_collection` unwraps the `lovelace/dashboards/create` handler to reach it; `dashboards._collection` raises a clear error if that ever changes. Only storage-mode dashboards are edited. YAML-mode ones are refused, and their config is **not returned** by get, because HA loads those files with `!secret` resolved. The Overview (`url_path: lovelace`, present only once it's in storage mode) can be saved but never deleted; the auto-generated default (`None`) is read-only. Saves are normalised through JSON, backed up as YAML (`dashboard_<url_path>-<stamp>.yaml`, reusable as `config_yaml`; deletes and settings changes back up `{dashboard: settings, config}`), verified by reading back, and rolled back by re-saving the old config if anything fails. `update_dashboard` changes title/icon/sidebar/admin through `async_update_item`, checks the dashboard and its frontend panel took the change, and otherwise puts the old settings back. This works for a storage-mode Overview too, because HA 2026.12 keeps it in the collection as `lovelace`. Backup pruning matches the exact `<base>-<stamp>.yaml` pattern so `dashboard_kitchen` never prunes `dashboard_kitchen-radio`.
- **Music Assistant (issue #12) goes through the client HA's `music_assistant` integration holds** (`entry.runtime_data.mass`), so no extra URL or token. The tools are offered only while exactly that integration is loaded, and refuse to run with more than one server. Kept small on purpose: list, rename, enable/disable, and sync groups. Provider settings and other player settings are neither returned nor accepted. The server saves unusable group members without an error, so `_check_members` repeats its compatibility check first, and every change is read back and undone if it differs. Player ids can hold characters a file name can't, so backups (`ma_player_<id>`, `ma_group_<id>`) keep the real id inside.
- **Marketplace (issue #13): search and check, never install.** Agreed with the owner: people connect any assistant, some easily misled or with approvals off, so protection must not depend on the assistant. There is no install tool; the user installs from a my link built from the catalog. Author text is returned only in `untrusted_` fields, shortened. `code_check.py` parses the code (never runs it) and returns fixed sentences plus cleaned file, server and package names, so text in the code can't reach the assistant; a clean result is never called safe. It checks what the Marketplace would install: the first folder in `custom_components`, or the release zip when `hacs.json` says so. After every install or update (dispatcher signals of `marketplace`), the installed files are checked and warnings become a **repair that isn't fixable**, because assistants can confirm fixable ones. Its id is made from the kinds of findings, so an ignored notice returns only for a new kind. Rules were tuned on 67 catalog integrations (14 got a warning); put common, usually harmless things in `NOTES`, not `WARNINGS`.
- **Installed code is compared with the checked code** (issue #13), because an author can move a tag to other code. Each check of the version to install stores a hash of every file (`.storage/mcp_config_editor.checked_code`, latest check of the last 20 repositories). After an install of the same version, a difference shows a second repair (`code_changed`, severity error). It can't block anything: the new code is on disk, but normally first runs at setup. Checking swapped code again makes it the new reference, so `changed` stays in the record and the install notice mentions it. The Marketplace replaces the whole folder, so the comparison is strict, except for data (never code) in `persistent_directory`. The tool (`installed: true`) also ignores data files and `__pycache__` added in use. Checked on 18 popular integrations with real GitHub downloads: all identical.
- **Ignoring a discovery (issue #32) copies core's `config_entries/ignore_flow`**, with the page's own conditions for its Ignore button: a discovery source and a unique ID. When an entry with that unique ID is already set up, core would remove and replace it, so that is refused. Integrations that use `DEFAULT_DISCOVERY_UNIQUE_ID` don't tell devices apart, so ignoring one ignores all; the result says so. There is no tool to undo it (deleting entries is left out on purpose) and no backup, because the user can stop ignoring it in the UI. Device names are chosen by the device, so they are returned as `untrusted_device_name`.
- **Sounds for announcements (issues #23 and #38).** They live in `www/sounds`, served at `/local` without a login, because Music Assistant only accepts a chime (`pre_announce_url`) that is an http(s) address ending in an audio type; `media-source://` doesn't work and Media folder files need a login. 0.7.0 only had `list_sounds`, which couldn't finish the job from a chat, so `add_sound` and `delete_sound` followed. `add_sound` takes an address, not base64, which would cost too many tokens.
- **`download.py` must never reach the local network.** Only https on port 443, names only (aiohttp skips the resolver for IP addresses), and every address a name leads to must be public, checked in the resolver that the connection uses, so it can't change after the check. Redirects are followed by hand with the same checks, without proxy or cookies. What a website sent never appears in an error. The contents must be audio by their first bytes and match the extension, because `/local` is Home Assistant's own origin. An assistant could put private text in an address it asks for; the tool can't prevent that (core's `play_media` has the same), so it is marked `open_world`.
- **`/local` right away:** the frontend only serves it if `www` existed at startup. The Marketplace makes an empty `www` too late for that. `_serve` registers it at once, but only when `www` holds nothing but `sounds`; otherwise the result asks for a restart. `delete_sound` looks for the file name in loaded automations and scripts and in their two files (disabled ones, blueprint inputs), not in dashboards. Copies of deleted and replaced sounds go to `mcp_config_editor_backups/sounds/`, outside `list_backups`.
- **Guidance for assistants belongs in tool descriptions.** The MCP Server doesn't send the `prompt` of `LLMTools` to clients (only through `prompts/get`), but `tools/list` does send names and descriptions. Anything important in the `*_PROMPT` constants must be in a description too.
- **`request_feature` (issue #19) only builds a link** to GitHub's new issue form: no network access, no token, nothing submitted. It is marked read-only, so it stays available with the MCP Server's Read-only option on. The link is limited to 8000 characters, because encoding can make text up to 12 times as long.
- HA 2026.12 uses **`probatio`** (a voluptuous fork) for schemas. `probatio.Required(..., description=...)` is supported.

## Layout
- `custom_components/mcp_config_editor/`
  - `__init__.py`: trivial setup/unload
  - `config_flow.py`: single confirm step (`single_config_entry: true`), and the settings screen with the switches
  - `access.py`: the groups of tools, whether each is on, and who may change that
  - `safety.py`: YAML parsing and webhook check (PyYAML only, testable without HA)
  - `helpers.py`: helper logic and tools (`mcp_config_editor__list_helpers`, `__save_helper`, `__delete_helper`)
  - `music_assistant.py`: Music Assistant logic and tools (`mcp_config_editor__ma_list_players`, `__ma_update_player`, `__ma_save_group`, `__ma_delete_group`)
  - `code_check.py`: static check of an integration's code (standard library only, testable without HA)
  - `marketplace.py`: Marketplace tools (`mcp_config_editor__marketplace_search`, `__marketplace_check_code`) and the notices after an install
  - `discovery.py`: the `mcp_config_editor__ignore_discovery` tool
  - `sounds.py`: the sound tools (`mcp_config_editor__list_sounds`, `__add_sound`, `__delete_sound`)
  - `download.py`: downloads a file from the internet, never from the local network
  - `feedback.py`: the `mcp_config_editor__request_feature` tool
  - `common.py`: write lock, backups, collection lookup and admin check, shared by the tool modules
  - `llm.py`: the platform entry point (`async_get_tools`), plus the script/automation/scene logic and tools (`mcp_config_editor__save_config`, `mcp_config_editor__delete_config`) and the backup tools (`mcp_config_editor__list_backups`, `mcp_config_editor__restore_backup`)
  - `dashboards.py`: dashboard logic and tools (`mcp_config_editor__list_dashboards`, `__get_dashboard_config`, `__create_dashboard`, `__update_dashboard`, `__save_dashboard_config`, `__delete_dashboard`)
  - `const.py`, `manifest.json`, `translations/en.json`
- `tests/test_safety.py`: unit tests for `safety.py`, needs only PyYAML
- `tests/test_code_check.py`: unit tests for `code_check.py`, needs only Python 3.14
- `tests/test_docs.py`: checks that the README, diagram and setup dialog cover every tool, needs only Python
- `tests/marketplace_test.py`: runs HA's real Marketplace against a catalog and repositories served locally (it replaces the default download profile), and installs for real
- `tests/settings_test.py`: the switches, over HTTP, with HA's real MCP Server as the assistant and its options API as the person
- `tests/sounds_test.py`: the sound tools with a real frontend and an HTTPS website on this machine (`tests/sound_website.py`, which only fakes the lookup of names)
- `tests/e2e_test.py`: boots a **real** HA core from a temp config dir and exercises everything
- `tests/music_assistant/`: a **real Music Assistant server** with two simulated speakers, for the Music Assistant tools
  - `install_server.py`: installs the pinned server version (`SERVER_VERSION`), or `--latest`, in `.venv-ma`
  - `server.py`: runs it with Music Assistant's own test harness (`music_assistant.testing`) and demo player provider
  - `e2e_test.py`: connects HA's own `music_assistant` integration to it; steps 1–5 check how the server behaves, 6–12 the tools

## Running the tests
Needs Python 3.14 and the exact HA version (pinned in `requirements-test.txt`):
```
uv python install 3.14
uv venv --python 3.14 .venv
uv pip install --python .venv -r requirements-test.txt
.venv/bin/python -W ignore tests/e2e_test.py   # ends with "ALL TESTS PASSED"
.venv/bin/python -W ignore tests/marketplace_test.py   # ends with "ALL MARKETPLACE TESTS PASSED"
.venv/bin/python -W ignore tests/settings_test.py   # ends with "ALL SETTINGS TESTS PASSED"
.venv/bin/python -W ignore tests/sounds_test.py   # ends with "ALL SOUND TESTS PASSED"
```
The Music Assistant test needs `ffmpeg` and its own server environment (about 1.6 GB):
```
uv pip install --python .venv -r requirements-test-ma.txt
python3 tests/music_assistant/install_server.py
.venv/bin/python -W ignore tests/music_assistant/e2e_test.py   # ends with "ALL MUSIC ASSISTANT TESTS PASSED"
```
It runs in its own workflow (`music-assistant.yml`): the pinned server on every push, and the newest release every week.

CI (`.github/workflows/`) runs the same test plus `hassfest` and HACS validation.
Tracebacks for `ffmpeg`, `infrared` and `radio_frequency` during boot are unrelated optional components and can be ignored. `pytest-homeassistant-custom-component` had no release for 2026.12 at the time of writing (installing it downgrades HA), hence the bootstrap-based script.

Status (28 Dec 2026): all e2e steps (1–35, plus 5b, 9b, 11b–11c and 19b–19e; 13–20 are dashboards, 21–29 backups, 30–34 helpers, 35 feature requests, 36–38 discovered devices, 39 sounds), all Music Assistant steps (1–12), all Marketplace steps (1–11), all settings steps (1–8), all sound steps (1–12), `tests/test_safety.py`, `tests/test_code_check.py` and `tests/test_docs.py` pass. MCP schema rendering was verified with `homeassistant.components.mcp_server.server._format_tool`.

## Facts checked against HA 2026.12.3 (for the README)
- HACS is built in as **Marketplace** since 2026.11 (`homeassistant/components/marketplace`): Settings → Marketplace → Add from link. It still reads `hacs.json`, and rewrites relative README image paths to raw.githubusercontent.com. My link: `marketplace_repository` (`hacs_repository` is the legacy alias).
- Developer tools moved: YAML reloads are at **Settings → Tools → YAML**.
- MCP Server's **Read-only** option hides every tool that changes something; the listing tools, the Marketplace tools and `request_feature` stay. Tool sets are named "Home Assistant" and "Device control".
- The UI editors write to the same `scripts.yaml` / `automations.yaml` / `scenes.yaml`.
- **Marketplace page** (checked by rendering it in HA 2026.12.3's real frontend): the subtitle is the GitHub repo description; README parts wrapped in `<!-- ha-marketplace:exclude-start -->` / `<!-- ha-marketplace:exclude-end -->` are hidden there (used for badges, anchor links, the install step and Development); `align="center"` is ignored. The icon comes from `custom_components/mcp_config_editor/brand/icon.png` (+ `icon@2x.png`) once installed; before install only a home-assistant/brands entry would show one. Without a GitHub release it shows a commit hash instead of a version.
- Rollback is covered by step 6 of `tests/e2e_test.py` (configuration.yaml switched to `script: {}` so the saved script can't load → error, file restored).

## Facts about Music Assistant (server 2.11.2, checked by `tests/music_assistant/e2e_test.py`)
- HA's account on the server has the **service** role: it may change players and groups (`config.players.write`) but not providers. The server only accepts that account over the app's internal connection, so the test uses another account with the same role.
- Disabling a player **removes its device and entity from HA**. Enabling it brings back the same entity id; it is `unavailable` for about 5 seconds and nothing can be grouped with it for about 7. Its area, custom name and entity id survive.
- Permanent group members are the group player's `group_members` setting. `players.set_members` only changes the current session.
- `create_group_player` **silently leaves out** members that are disabled, unavailable or incompatible, so compare what was saved with what was asked for.
- Simulated speakers can't show whether real ones (such as Sonos with WiiM) can be grouped or play in sync.

## Supported setup
- Home Assistant 2026.12 or later (`hacs.json`), with the official MCP Server integration exposing the "Home Assistant" tool set and Read-only off.
- `configuration.yaml` using the default `!include scripts.yaml / automations.yaml / scenes.yaml`.

## Next steps (wishlist)
Done in the first commit: renamed from the working name "Claude Builder" (`claude_builder`) to **MCP Config Editor** (`mcp_config_editor`), because it works with any MCP client. Also added `hacs.json`, which both HACS and Home Assistant's built-in **Marketplace** (it replaced HACS in 2026.11) require, MIT licence, public README and CI.

1. **Watch the first CI run** and fix anything hassfest or HACS flag. HACS checks for brands, topics and description are ignored until the repo goes public.
2. **Port the e2e script to pytest** once `pytest-homeassistant-custom-component` supports 2026.12+.
3. **Before going public:** add repo topics and a description, cut GitHub releases so the Marketplace shows versions (`v0.1.1` done 20 Dec 2026, the first release, with the dashboard tools; `v0.2.0` adds dashboard settings, dry-run diffs, backups and helpers; `v0.3.0` adds the Music Assistant tools; `v0.4.0` adds Marketplace search, the code check and feature requests; `v0.5.0` compares installed integrations with the checked code; `v0.6.0` adds switches for groups of tools; `v0.7.0` adds ignoring discovered devices and help with sounds for announcements; `v0.8.0` adds adding and deleting sounds). To release: check the docs rule above, bump `version` in `manifest.json` via a PR, merge, then create the release on `main` with tag `vX.Y.Z`, and consider submitting a brand icon to home-assistant/brands.
4. **Possible features** are tracked as GitHub issues (label `enhancement`), not in the README: from the Marketplace issue (#13) only maybes are left: an AI review of the code, and an optional install tool, off by default (the owner parked it on 28 Dec 2026). Adding a sound that has no internet address (#23) isn't possible yet: the user copies it. Left out of the Music Assistant tools (#12): provider settings and which protocol a player uses. Backup settings (#33) were dropped on 28 Dec 2026: they are rarely changed, and the ones that matter (locations, encryption) shouldn't be an assistant's to change. Ignoring discovered devices (#32), the feature request tool (#19), helpers (#5), dashboards (#4), their settings (#10), the dry-run diff (#7) and listing/restoring backups (#6) are done.
5. **First real use once installed on the owner's Green:** "Kitchen Radio 1" and "Kitchen Radio 2" scripts on `media_player.kitchen` (Sonos Play) using the BBC UK HLS streams `http://as-hls-uk-live.akamaized.net/pool_74208725/live/uk/bbc_radio_two/bbc_radio_two.isml/bbc_radio_two-audio%3d320000.norewind.m3u8` and `.../pool_01505109/live/uk/bbc_radio_one/bbc_radio_one.isml/bbc_radio_one-audio%3d320000.norewind.m3u8`, plus Jazz FM via a Sonos favourite (direct AAC stream rejected with UPnP 714).
