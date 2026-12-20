"""Safety checks on configuration sent by the agent.

This module needs only the standard library and PyYAML, so that it can be
tested without Home Assistant.
"""

from __future__ import annotations

from typing import Any

import yaml

# Plain PyYAML loader. Home Assistant registers its own tags (!include,
# !env_var, !secret, !input, ...) on its own loader subclasses, not on this
# one, so any tag beyond standard YAML is refused here.
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)

_TRUE = {"true", "yes", "on", "1", "enable"}


class UnsafeConfigError(ValueError):
    """The configuration is invalid or not allowed."""


def parse_config_yaml(text: str) -> Any:
    """Parse configuration YAML sent by the agent.

    Home Assistant's own YAML loader resolves tags such as !include and
    !env_var at parse time. That would let the agent read any file the Home
    Assistant process can read (for example .storage/auth, which holds every
    user's refresh tokens) or environment variables (such as SUPERVISOR_TOKEN)
    and have them saved into scripts.yaml. Only standard YAML is accepted.
    """
    try:
        return yaml.load(text, Loader=_LOADER)  # noqa: S506 - safe loader
    except yaml.constructor.ConstructorError as err:
        raise UnsafeConfigError(
            "YAML tags such as !include, !env_var, !secret and !input are "
            f"not allowed in config_yaml: {err.problem}"
        ) from err
    except yaml.YAMLError as err:
        raise UnsafeConfigError(f"Invalid YAML: {err}") from err


def _is_local_only(value: Any) -> bool:
    if value is True:
        return True
    return isinstance(value, str) and value.strip().lower() in _TRUE


def find_public_webhooks(value: Any, path: str = "") -> list[str]:
    """Return the paths of webhook triggers that accept requests from anywhere.

    A webhook trigger with local_only: false is reachable from the internet
    (for example through Home Assistant Cloud), and its webhook id is then
    the only credential. Webhook triggers are local only by default.
    """
    found: list[str] = []
    if isinstance(value, dict):
        kind = value.get("trigger", value.get("platform"))
        if kind == "webhook" and not _is_local_only(value.get("local_only", True)):
            found.append(path or "/")
        for key, item in value.items():
            found.extend(find_public_webhooks(item, f"{path}/{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found.extend(find_public_webhooks(item, f"{path}/{index}"))
    return found


def check_no_public_webhooks(config: Any) -> None:
    """Raise if the configuration has a webhook trigger open to the internet."""
    if found := find_public_webhooks(config):
        raise UnsafeConfigError(
            "Webhook triggers with local_only: false are not allowed, because "
            "anyone who learns the webhook id could trigger them from the "
            "internet. Remove local_only (it defaults to true) or set it to "
            f"true. Found at: {', '.join(found)}"
        )


def check_dashboard_config(config: Any) -> None:
    """Raise unless the value looks like a dashboard configuration.

    This is a light check of the shape: the frontend validates the cards
    themselves. A dashboard has a list of views, or a strategy that
    generates them.
    """
    if not isinstance(config, dict):
        raise UnsafeConfigError("config_yaml must be a YAML mapping.")
    views = config.get("views")
    strategy = config.get("strategy")
    if views is None and strategy is None:
        raise UnsafeConfigError(
            "A dashboard configuration needs views (a list of views) or a "
            "strategy."
        )
    if views is not None:
        if not isinstance(views, list):
            raise UnsafeConfigError("views must be a list of views.")
        for index, view in enumerate(views):
            if not isinstance(view, dict):
                raise UnsafeConfigError(f"views/{index} must be a mapping.")
    if strategy is not None and not (
        isinstance(strategy, dict) and isinstance(strategy.get("type"), str)
    ):
        raise UnsafeConfigError("strategy must be a mapping with a type.")
