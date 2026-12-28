"""A tool that prepares a feature request for MCP Config Editor.

It only builds a link to GitHub's new issue form, filled in. Nothing is sent
from Home Assistant: the user reviews the request and submits it with their own
GitHub account.

What it is for has to be in the tool's description. The MCP Server does not
send the prompt of LLMTools to clients on its own, but it does send these.
"""

from __future__ import annotations

from urllib.parse import quote, urlencode

import probatio

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.llm import (
    LLMContext,
    Tool,
    ToolAnnotations,
    ToolInput,
    ToolResult,
)
from homeassistant.loader import async_get_integration

from .access import disabled_groups
from .common import require_admin
from .const import DOMAIN, ISSUES_URL

_MAX_TITLE = 120
_MAX_DETAILS = 1500
# GitHub refuses addresses much longer than this. Encoding makes emoji 12 times as long, so
# the limits above are not enough on their own.
_MAX_URL = 8000


def _text(max_length: int) -> probatio.All:
    return probatio.All(cv.string, probatio.Length(min=1, max=max_length))


class RequestFeatureTool(Tool):
    """Prepare a feature request."""

    name = "mcp_config_editor__request_feature"
    title = "Prepare a feature request"
    description = (
        "Prepare a feature request for MCP Config Editor, the integration behind "
        "the mcp_config_editor tools. Use it when the user wants to change "
        "something in Home Assistant and none of the available tools can do it: "
        "offer this instead of only saying that it isn't possible or giving "
        "manual steps. It returns a link to a filled-in GitHub issue form; "
        "nothing is submitted. Give the user new_issue_url to review and submit "
        "with their own GitHub account. If you have GitHub tools, first look for "
        "a duplicate in the open issues (existing_issues_url), and only create "
        "the issue yourself if the user agrees. Issues are public: leave out "
        "names, addresses, URLs, tokens and other private details. If every tool "
        "that changes something is missing, don't request one: the MCP Server's "
        "Read-only option is probably on, so tell the user that. The result's "
        "turned_off lists the kinds of tools the user turned off in MCP Config "
        "Editor's settings. If one of those would do it, don't give the link: "
        "say that it is turned off, and don't look for another way to do it."
    )
    annotations = ToolAnnotations(
        read_only=True, destructive=False, idempotent=True, open_world=False
    )
    integration = DOMAIN
    parameters = probatio.Schema(
        {
            probatio.Required(
                "title",
                description=f"A short title, at most {_MAX_TITLE} characters.",
            ): _text(_MAX_TITLE),
            probatio.Required(
                "details",
                description=(
                    "What the user wanted, why the current tools can't do it and "
                    f"what a new tool should do. At most {_MAX_DETAILS} characters."
                ),
            ): _text(_MAX_DETAILS),
        }
    )

    async def async_call(
        self, hass: HomeAssistant, tool_input: ToolInput, llm_context: LLMContext
    ) -> ToolResult:
        """Build the link."""
        await require_admin(hass, llm_context)
        try:
            args = self.parameters(tool_input.tool_args)
        except probatio.Invalid as err:
            return ToolResult(data={"error": str(err)}, error=True)
        title, details = args["title"].strip(), args["details"].strip()
        if not title or not details:
            return ToolResult(
                data={"error": "The title and details must not be empty."}, error=True
            )
        integration = await async_get_integration(hass, DOMAIN)
        body = (
            f"{details}\n\n---\n"
            f"MCP Config Editor {integration.version}, Home Assistant {HA_VERSION}\n"
        )
        query = urlencode({"title": title, "body": body}, quote_via=quote)
        url = f"{ISSUES_URL}/new?{query}"
        if len(url) > _MAX_URL:
            return ToolResult(
                data={
                    "error": "The request is too long for a link. Shorten the "
                    "details, or use fewer emoji and special characters."
                },
                error=True,
            )
        return ToolResult(
            data={
                "submitted": False,
                "new_issue_url": url,
                "existing_issues_url": ISSUES_URL,
                "turned_off": disabled_groups(hass),
            }
        )
