<p align="center">
  <img src="docs/assets/hero.svg" width="100%" alt="MCP Config Editor: let your AI build Home Assistant scripts, automations, dashboards and more, safely. An AI assistant is asked to make a kitchen radio script; the change is validated, backed up, saved and reloaded.">
</p>

<!-- ha-marketplace:exclude-start -->
<p align="center">
  <a href="https://www.home-assistant.io/integrations/marketplace"><img src="https://img.shields.io/badge/Marketplace-add%20from%20link-41BDF5?style=for-the-badge&logo=homeassistant&logoColor=white" alt="Install from Home Assistant's Marketplace"></a>
  <a href="https://www.home-assistant.io/"><img src="https://img.shields.io/badge/Home%20Assistant-2026.12%2B-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white" alt="Home Assistant 2026.12 or later"></a>
  <a href="https://github.com/anothem/ha-mcp-config-editor/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/anothem/ha-mcp-config-editor/tests.yml?branch=main&style=for-the-badge&label=tests" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-MIT-8B5CF6?style=for-the-badge" alt="MIT licence"></a>
</p>
<!-- ha-marketplace:exclude-end -->

<h3 align="center">Your AI can already see your home.<br>Now it can build it, too.</h3>

<!-- ha-marketplace:exclude-start -->
<p align="center">
  <a href="#-get-started"><b>Get started</b></a> &nbsp;·&nbsp;
  <a href="#-how-it-works"><b>How it works</b></a> &nbsp;·&nbsp;
  <a href="#%EF%B8%8F-safe-by-design"><b>Safety</b></a> &nbsp;·&nbsp;
  <a href="#-things-to-ask"><b>Examples</b></a> &nbsp;·&nbsp;
  <a href="#-faq"><b>FAQ</b></a>
</p>

<br>
<!-- ha-marketplace:exclude-end -->

Home Assistant's official **[Model Context Protocol Server](https://www.home-assistant.io/integrations/mcp_server/)** lets an AI assistant read your scripts, automations and scenes, and run them. What it can't do is **write** them, or touch your dashboards and helper settings at all.

**MCP Config Editor** fills that gap. Ask in plain language for *"a scene for movie night"*, *"an automation that turns the porch light on at sunset"*, *"a dashboard for the kitchen tablet"* or *"a helper that counts the coffees"*, and your assistant saves it straight into Home Assistant. It's checked with the same validators as the built-in editors, the previous version is backed up first, and the change is rolled back automatically if anything goes wrong.

It can also manage your **Music Assistant** players and speaker groups, ignore **discovered devices** you don't want, add your own **chimes** and use them in announcements, put back an earlier **backup**, and search the **Marketplace** for community integrations and check their code before you install one.

There's no new server, port, URL or token: it plugs into the MCP Server you already use. And **you choose what an assistant gets**: each group of tools has its own switch, which a connected assistant can't flip.

<br>

## ✨ Features

<table>
  <tr>
    <td width="33%" valign="top">
      <h3>🛠️ Create &amp; edit</h3>
      Scripts, automations, scenes, dashboards and helpers: create new ones or replace existing ones, including those you made in the UI. Also adds your own chimes and plays them in announcements.
    </td>
    <td width="33%" valign="top">
      <h3>🗑️ Delete &amp; tidy up</h3>
      Removes a script, automation or scene from its YAML file and its entity from Home Assistant, or deletes a dashboard, helper or Music Assistant group, after taking a backup. Also ignores discovered devices you don't want.
    </td>
    <td width="33%" valign="top">
      <h3>🧪 Dry run</h3>
      Ask the AI to check a configuration without saving it, and to show you exactly which lines of a script, automation or scene would change. Errors come straight from Home Assistant's validators.
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <h3>⏪ Undo</h3>
      Every change to your configuration is backed up first. Ask the AI to list the backups and put one back, even for a deleted dashboard or helper.
    </td>
    <td width="33%" valign="top">
      <h3>🎵 Music Assistant</h3>
      Rename, enable or disable players, and create or change permanent speaker groups, through the Music Assistant connection Home Assistant already has.
    </td>
    <td width="33%" valign="top">
      <h3>🛍️ Marketplace</h3>
      Search for community integrations, cards and themes, and check an integration's code for warning signs. Only you can install one, and afterwards you're told if it isn't the code that was checked.
    </td>
  </tr>
  <tr>
    <td width="33%" valign="top">
      <h3>🔐 You're in charge</h3>
      Switch off any group of tools you don't want an assistant to have. The rest is offered only in Home Assistant's admin-only tool set, and every call re-checks that the user is an admin.
    </td>
    <td width="33%" valign="top">
      <h3>🧱 No new attack surface</h3>
      No extra endpoint, webhook or token. Reached only through the official MCP Server and your normal login.
    </td>
    <td width="33%" valign="top">
      <h3>↩️ Self-healing</h3>
      If Home Assistant can't load the change, the previous version is restored and reloaded automatically.
    </td>
  </tr>
</table>

<br>

## 🧭 How it works

<p align="center">
  <img src="docs/assets/how-it-works.svg" width="100%" alt="Diagram: your AI client signs in with Home Assistant OAuth to the official MCP Server at /api/mcp. It exposes the admin-only Home Assistant tool set, to which MCP Config Editor adds tools for scripts, automations and scenes, dashboards and helpers, backups, discovered devices, chimes for announcements, Music Assistant and the Marketplace. Changes to scripts.yaml, automations.yaml and scenes.yaml are validated, backed up, written and reloaded, keeping the last 30 backups.">
</p>

MCP Config Editor is an **LLM tools platform**. Home Assistant's built-in `llm` integration discovers it and adds these tools to the **"Home Assistant"** tool set, which the MCP Server already exposes to your assistant:

| Tool | What it does |
|:--|:--|
| `mcp_config_editor__save_config` | Create or replace a script, automation or scene. Set `dry_run` to validate it and get a diff of what would change, without saving. |
| `mcp_config_editor__delete_config` | Delete a script, automation or scene. |
| `mcp_config_editor__list_dashboards` | List dashboards: url, title, icon, mode, and whether they can be edited. |
| `mcp_config_editor__get_dashboard_config` | Read a dashboard's configuration as YAML, as in its raw configuration editor. |
| `mcp_config_editor__create_dashboard` | Add a new dashboard, like **Settings → Dashboards → Add dashboard**. |
| `mcp_config_editor__update_dashboard` | Change a dashboard's title, icon, sidebar visibility or admin-only setting. |
| `mcp_config_editor__save_dashboard_config` | Replace a dashboard's configuration. Set `dry_run` to validate only. |
| `mcp_config_editor__delete_dashboard` | Delete a dashboard. |
| `mcp_config_editor__list_helpers` | List helpers with their settings. |
| `mcp_config_editor__save_helper` | Create or update a helper: toggle, button, date/time, number, dropdown, text, counter or timer. Set `dry_run` to validate only. |
| `mcp_config_editor__delete_helper` | Delete a helper. |
| `mcp_config_editor__list_backups` | List the backups of each file, dashboard and helper, newest first. |
| `mcp_config_editor__restore_backup` | Put a backup back, including a deleted dashboard or helper. Set `dry_run` to see what would change. |
| `mcp_config_editor__ma_list_players` | List Music Assistant's players and groups, including disabled ones. |
| `mcp_config_editor__ma_update_player` | Rename, enable or disable a Music Assistant player. |
| `mcp_config_editor__ma_save_group` | Create a permanent Music Assistant sync group, or change its name or members. |
| `mcp_config_editor__ma_delete_group` | Delete a Music Assistant sync group. |
| `mcp_config_editor__marketplace_search` | Search the Marketplace for community integrations, dashboard cards, themes and templates. You get a link to install one yourself. |
| `mcp_config_editor__marketplace_check_code` | Check a community integration's code for warning signs before you install it, and afterwards whether what got installed is the code that was checked. |
| `mcp_config_editor__ignore_discovery` | Ignore a device or service that Home Assistant discovered and you don't want, like the **Ignore** button in **Settings → Devices & services**. |
| `mcp_config_editor__list_sounds` | List your own sounds, such as chimes, with the address and action to use in an announcement. |
| `mcp_config_editor__add_sound` | Copy a sound (MP3, WAV, OGG or FLAC, at most 5 MB) from an `https` address on the internet into Home Assistant. |
| `mcp_config_editor__delete_sound` | Delete a sound, unless an automation or script still uses it. |
| `mcp_config_editor__request_feature` | When none of the tools can do what you want, prepare a feature request for you to review and submit. |

Your assistant keeps using the MCP Server's own tools to **read** scripts, automations and scenes and **run** them. These tools add the missing **write**, plus what the MCP Server doesn't cover at all: dashboards, helper settings, backups, Music Assistant's settings, sounds for announcements, ignoring discovered devices and the Marketplace.

You can [switch off any group of these tools](#choose-what-it-can-use). Only `request_feature` is always there; it just prepares a link.

For **announcements with your own chime**, give the assistant the address of the sound file. It's copied into the `www/sounds` folder next to `configuration.yaml`, so the chime doesn't depend on the internet afterwards. For a file that isn't online, copy it there yourself with a file app such as Samba share or File editor. If the `www` folder was new and other things are in it too, Home Assistant has to be restarted once; the assistant tells you. Anyone who can reach your Home Assistant can open files in `www` without logging in, so don't keep anything private there. A deleted or replaced sound is copied to `/config/mcp_config_editor_backups/sounds/`; `list_backups` doesn't show these, so copy one back by hand if you need it.

Helper tools work on helpers made in the UI. Ones defined in YAML are listed, but not edited.

The `ma_` tools are only there while Home Assistant's **Music Assistant** integration is connected, and use its connection. Disabling a player removes its entity from Home Assistant, and enabling it brings the same entity back. A deleted group that is restored gets a new id. Provider settings, such as accounts, are out of reach.

An ignored device isn't suggested again, also after a restart. To undo it, go to **Settings → Devices & services**, open the menu at the top right, choose **Show ignored integrations**, then **Stop ignoring**. A device that is already set up is refused, because ignoring it would remove it. A few integrations don't tell their devices apart; ignoring one then ignores everything that integration discovers, and the result says so.

The `marketplace_` tools are only there while Home Assistant's **Marketplace** is running. They never install anything; [using it safely](#-using-it-safely) explains why.

Dashboard tools work on dashboards made in the UI (**storage mode**). Dashboards defined in YAML files are refused, because they're managed in files. The default Overview can be edited once you've taken control of it (its url is then `lovelace`), but it is never deleted.

<br>

## 🛡️ Safe by design

<p align="center">
  <img src="docs/assets/safety.svg" width="100%" alt="Every save goes through five steps: validate with the UI editors' validators, back up the file keeping the last 30 copies, write atomically, reload without a restart, and verify the entity exists and isn't unavailable. If anything fails, the backup is restored and reloaded automatically.">
</p>

<table>
  <tr>
    <td valign="top">✅</td>
    <td><b>Validated first.</b> The same validators as Home Assistant's UI editors. Invalid configuration is rejected before anything touches disk.</td>
  </tr>
  <tr>
    <td valign="top">💾</td>
    <td><b>Always backed up.</b> <code>scripts.yaml</code>, <code>automations.yaml</code> or <code>scenes.yaml</code>, or the dashboard's current configuration (and its settings, when those change) or the helper's or Music Assistant player's settings, is copied to <code>/config/mcp_config_editor_backups/</code> before every write. The last 30 copies of each are kept. Ask the AI to list them or put one back; that is backed up too, so it can be undone.</td>
  </tr>
  <tr>
    <td valign="top">⚛️</td>
    <td><b>Atomic writes.</b> A half-written file is never left behind, and keys are written in the same order as the UI editors, so diffs stay tidy.</td>
  </tr>
  <tr>
    <td valign="top">↩️</td>
    <td><b>Automatic rollback.</b> If the reload fails, or the entity ends up missing or <code>unavailable</code>, the backup goes back and Home Assistant reloads it. A dashboard, helper or Music Assistant change that fails is undone the same way.</td>
  </tr>
  <tr>
    <td valign="top">🙈</td>
    <td><b>No file or environment access.</b> <code>config_yaml</code> must be plain YAML, for dashboards too. Home Assistant tags such as <code>!include</code>, <code>!env_var</code>, <code>!secret</code> and <code>!input</code> are refused, so the AI can't read files (like <code>.storage/auth</code> or <code>secrets.yaml</code>) or environment variables (like <code>SUPERVISOR_TOKEN</code>) into your configuration.</td>
  </tr>
  <tr>
    <td valign="top">🌐</td>
    <td><b>No public webhooks.</b> Webhook triggers with <code>local_only: false</code> are refused, in automations and in scripts' <code>wait_for_trigger</code>, so the AI can't create an internet-reachable URL whose id is the only credential.</td>
  </tr>
  <tr>
    <td valign="top">🔔</td>
    <td><b>Only sounds, only from the internet.</b> A sound is downloaded over <code>https</code>, and addresses that lead into your home network are refused, also after a redirect. Its contents must be MP3, WAV, OGG or FLAC audio of at most 5 MB, and it's saved in the one <code>www/sounds</code> folder under a plain file name.</td>
  </tr>
  <tr>
    <td valign="top">🛍️</td>
    <td><b>Nothing gets installed for you.</b> A community integration is code with full access to Home Assistant, so there is no install tool: only you can press <b>Install</b>. While this integration is running, each integration the Marketplace installs or updates is also checked automatically, and you get a notice in <b>Settings → Repairs</b> if something stands out, even if the AI doesn't mention it. If its code was checked beforehand, you're also told when what got installed is different, because an author can change the code behind a version number.</td>
  </tr>
  <tr>
    <td valign="top">🔌</td>
    <td><b>Off switches.</b> Turn off any group of tools in the integration's settings. It stops working straight away, for restoring backups too, and an assistant connected through the MCP Server can't open or change those settings. The tools exist only while the integration is loaded: disable or remove it and they all disappear.</td>
  </tr>
</table>

<br>

## 🧠 Using it safely

An AI assistant can be tricked by text it reads. A web page, an email or an integration's description can contain hidden instructions, and no assistant spots all of them. This is called **prompt injection**. The protections above work with every assistant, but some choices are yours:

- **Let your AI app ask first.** Keep approval on for every tool that changes something. Every tool here is labelled as read-only or not, but apps use those labels differently.
- **Turn off what you don't need.** [Switch off](#choose-what-it-can-use) the groups of tools you don't use. A tool that isn't there can't be misused.
- **Keep other content out.** Don't let the assistant browse the web or read your email in the same chat that controls your home.
- **Only want to ask questions?** Turn on **Read-only** in the MCP Server's options. It covers its main address (`/api/mcp`); each tool set also has its own address, which ignores this option.
- **Before you install** something from the Marketplace, compare the name and author on its page with what you expected.
- **After you install** it, look in **Settings → Repairs** before you set it up. A new integration's code usually first runs when setup starts.
- **Type passwords into Home Assistant**, not into the chat.

**What the code check can't do.** It looks for plain warning signs, such as running system commands or reading login files, and lists the servers the code names. It never proves that code is safe: hidden behaviour can slip through, it doesn't look inside the extra packages an integration installs, and it doesn't check dashboard cards, themes or templates. What got installed can only be compared if that same version was checked first, and a difference is reported, not blocked. A warning isn't proof of harm either, as many good integrations have a reason for what they do.

**What this integration can't limit.** Home Assistant's own AI tools are powerful too. They can run almost any action, including updating a community integration you already have. The switches here only cover this integration's tools, and can't stop someone, or an assistant, that uses Home Assistant signed in as you, for example in a browser.

<br>

## 🚀 Get started

**You'll need** Home Assistant **2026.12 or later**, with the **Model Context Protocol Server** integration set up. In its options, expose the **Home Assistant** tool set (or turn on *Expose all AI tools*) and leave **Read-only** off, because read-only hides any tool that changes something.

<!-- ha-marketplace:exclude-start -->
### Install

<a href="https://my.home-assistant.io/redirect/marketplace_repository/?owner=anothem&repository=ha-mcp-config-editor&category=integration"><img src="https://my.home-assistant.io/badges/marketplace_repository.svg" alt="Open your Home Assistant instance and show this repository in the Marketplace." height="40"></a>

Click the button and confirm adding the repository. Or go to **Settings → Marketplace → Add from link**, paste `https://github.com/anothem/ha-mcp-config-editor` and choose **Integration**. Adding a repository from a link asks you to connect GitHub first.

Then **Install** it and restart Home Assistant.

<details>
<summary><b>Manual install, without the Marketplace</b></summary>
<br>

Copy `custom_components/mcp_config_editor` into `/config/custom_components/` and restart Home Assistant.

</details>

<!-- ha-marketplace:exclude-end -->

### Add the integration

<a href="https://my.home-assistant.io/redirect/config_flow_start/?domain=mcp_config_editor"><img src="https://my.home-assistant.io/badges/config_flow_start.svg" alt="Open your Home Assistant instance and start setting up MCP Config Editor." height="40"></a>

Or go to **Settings → Devices & services → Add integration → MCP Config Editor** and press **Submit**.

### Choose what it can use

Optional: everything is on to start with. Go to **Settings → Devices & services → MCP Config Editor** and press the **gear** (*Configure*) to switch groups of tools on or off:

- Scripts, automations and scenes
- Dashboards
- Helpers
- Backups
- Music Assistant
- Marketplace
- Discovered devices
- Sounds for announcements

A change works straight away, without a restart. Backups are still made, and new Marketplace installs still checked, when their tools are off.

### Reconnect your assistant

Home Assistant doesn't tell connected clients that new tools exist, so reconnect your MCP client (or start a new chat) to load the new tools. Do the same after changing what it can use. That's it.

<br>

## 💬 Things to ask

> 🎵 *"Make a script called Kitchen Radio that plays BBC Radio 2 on the kitchen speaker."*

> 🌅 *"Add an automation that turns the porch light on at sunset and off at 11 pm."*

> 🔔 *"When the washing machine finishes, play my washer chime in the kitchen and say it's done."*

> 📥 *"Add the chime from this address to Home Assistant: https://…/ding.mp3"*

> 🎬 *"Create a Movie Night scene: lounge lights at 20 %, warm white, and the TV on."*

> 🔧 *"My hallway motion automation fires twice. Read it, fix it and save it."*

> 📱 *"Make a Kitchen dashboard for the tablet with buttons for Radio 1, Radio 2 and Off, and the kitchen speaker's media controls."*

> 🔢 *"Make a counter helper for the coffees we drink, and add one each time the coffee machine runs."*

> 🔊 *"Make a permanent Music Assistant group called Downstairs with the kitchen and lounge speakers."*

> 🧪 *"Dry-run this automation and tell me what's wrong with it."*

> 🧹 *"Delete the old Christmas lights automations."*

> 🙈 *"Ignore the discovered devices I don't use. Show me the list first."*

> ⏪ *"Put back the last backup of my automations, but show me what would change first."*

> 🛍️ *"Is there an integration for Octopus Energy in the Marketplace? Check its code before you recommend it."*

> 🔍 *"I've installed it. Is it the same code you checked?"*

<br>

## ❓ FAQ

<details>
<summary><b>Which AI assistants does it work with?</b></summary>
<br>

Any client that connects to Home Assistant's official MCP Server. The tools are ordinary MCP tools, so nothing is specific to one AI vendor.

</details>

<details>
<summary><b>Why not just use a standalone Home Assistant MCP server?</b></summary>
<br>

A separate server is another way into your Home Assistant, with its own address and its own credentials to look after. MCP Config Editor adds nothing reachable from outside: it only adds tools to the MCP Server that comes with Home Assistant, behind the login you already use.

</details>

<details>
<summary><b>Can it edit automations I built in the UI?</b></summary>
<br>

Yes. The UI editors store scripts, automations and scenes in the same `scripts.yaml`, `automations.yaml` and `scenes.yaml` files, so your assistant can read one with the MCP Server's tools, change it and save it back.

</details>

<details>
<summary><b>How do I restore a backup?</b></summary>
<br>

Usually you can just ask your assistant to put a backup back. To do it yourself for scripts, automations or scenes: backups are timestamped copies in `/config/mcp_config_editor_backups/`. Copy the one you want over the original file, then go to **Settings → Tools → YAML** and reload **Scripts**, **Automations** or **Scenes**.

</details>

<details>
<summary><b>Does it work with packages or split configuration?</b></summary>
<br>

Not yet. It always edits `scripts.yaml`, `automations.yaml` and `scenes.yaml` in your config folder, so they must be included as in the default `configuration.yaml`:

```yaml
script: !include scripts.yaml
automation: !include automations.yaml
scene: !include scenes.yaml
```

If they aren't, a save can't load and is rolled back with an error, so nothing breaks.

</details>

<details>
<summary><b>Can it install integrations from the Marketplace?</b></summary>
<br>

No. It can search the Marketplace, check an integration's code and give you a link, but only you can press **Install**. Afterwards it can tell you whether what got installed is the code it checked. [Using it safely](#-using-it-safely) explains why.

</details>

<details>
<summary><b>Can I stop it from changing some things, such as my dashboards?</b></summary>
<br>

Yes. [Switch off](#choose-what-it-can-use) that group of tools in the integration's settings. Only a person can switch it back on: a connected assistant that tries to open or change these settings is refused.

</details>

<details>
<summary><b>Can non-admin users use it?</b></summary>
<br>

No. The tools are only offered in the admin-only "Home Assistant" tool set, never in the voice assistant's "Device control" set, and each call checks again that the user is an admin.

</details>

<br>

## 💡 Ideas and feedback

Planned features and ideas are tracked as [GitHub issues](https://github.com/anothem/ha-mcp-config-editor/issues?q=is%3Aissue+is%3Aopen+label%3Aenhancement). Suggestions welcome: ask your assistant to prepare a feature request, which gives you a filled-in form to review and submit with your own GitHub account, or [open an issue](https://github.com/anothem/ha-mcp-config-editor/issues/new).

<!-- ha-marketplace:exclude-start -->
<br>

## 🧑‍💻 Development

<details>
<summary><b>Run the end-to-end tests</b></summary>
<br>

The tests boot a **real** Home Assistant core from a temporary config directory. You need Python 3.14:

```bash
uv python install 3.14
uv venv --python 3.14 .venv
uv pip install --python .venv -r requirements-test.txt
.venv/bin/python -W ignore tests/e2e_test.py   # ends with "ALL TESTS PASSED"
.venv/bin/python -W ignore tests/marketplace_test.py   # ends with "ALL MARKETPLACE TESTS PASSED"
.venv/bin/python -W ignore tests/settings_test.py   # ends with "ALL SETTINGS TESTS PASSED"
```

The Music Assistant tools are tested against a real Music Assistant server with simulated speakers; [CLAUDE.md](CLAUDE.md) explains how to run it.

`tests/test_docs.py` checks that this page, its diagram and the setup dialog cover every tool. CI runs the same tests plus `hassfest` and HACS validation. Design notes live in [CLAUDE.md](CLAUDE.md).

</details>
<!-- ha-marketplace:exclude-end -->

<br>

---

<p align="center"><sub>MIT licensed · Made for the Home Assistant community</sub></p>
<p align="center"><sub>An independent project, not affiliated with or endorsed by Home Assistant or the Open Home Foundation.</sub></p>
