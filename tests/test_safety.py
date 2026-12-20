"""Unit tests for safety.py. Needs only PyYAML: python tests/test_safety.py"""

import importlib.util
import os

_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "custom_components", "mcp_config_editor", "safety.py",
)
_spec = importlib.util.spec_from_file_location("safety", _PATH)
safety = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(safety)


def _raises(func, *args) -> str:
    try:
        func(*args)
    except safety.UnsafeConfigError as err:
        return str(err)
    raise AssertionError(f"{func.__name__}{args!r} did not raise")


def test_plain_yaml_parses() -> None:
    assert safety.parse_config_yaml("alias: x\nsequence: []\n") == {"alias": "x", "sequence": []}


def test_home_assistant_tags_refused() -> None:
    os.environ["MCE_TEST_SECRET"] = "leaked"
    for text in (
        "alias: !include /etc/hostname",
        "alias: !include .storage/auth",
        "alias: !include_dir_named .storage",
        "alias: !include_dir_merge_list x",
        "alias: !env_var MCE_TEST_SECRET",
        "alias: !secret api_key",
        "alias: !input x",
        "alias: !!python/object/apply:os.getcwd []",
    ):
        msg = _raises(safety.parse_config_yaml, text)
        assert "not allowed" in msg, msg
        assert "leaked" not in msg


def test_invalid_yaml() -> None:
    assert "Invalid YAML" in _raises(safety.parse_config_yaml, "alias: [unclosed")


def test_webhooks() -> None:
    public = [
        {"triggers": [{"trigger": "webhook", "webhook_id": "a", "local_only": False}]},
        {"trigger": [{"platform": "webhook", "webhook_id": "a", "local_only": "false"}]},
        {"triggers": [{"trigger": "webhook", "webhook_id": "a", "local_only": None}]},
        # A script waiting for a webhook
        {"sequence": [{"wait_for_trigger": [{"trigger": "webhook", "webhook_id": "a", "local_only": False}]}]},
        # Nested in a choose
        {"actions": [{"choose": [{"sequence": [{"wait_for_trigger": {"platform": "webhook", "webhook_id": "a", "local_only": 0}}]}]}]},
    ]
    for config in public:
        assert safety.find_public_webhooks(config), config
        assert "local_only" in _raises(safety.check_no_public_webhooks, config)

    local = [
        {"triggers": [{"trigger": "webhook", "webhook_id": "a"}]},
        {"triggers": [{"trigger": "webhook", "webhook_id": "a", "local_only": True}]},
        {"triggers": [{"platform": "webhook", "webhook_id": "a", "local_only": "true"}]},
        {"triggers": [{"trigger": "state", "entity_id": "x", "local_only": False}]},
        {"alias": "webhook", "sequence": []},
        None,
        "text",
    ]
    for config in local:
        assert safety.find_public_webhooks(config) == [], config
        safety.check_no_public_webhooks(config)

    assert safety.find_public_webhooks(public[3]) == ["/sequence/0/wait_for_trigger/0"]


def test_dashboard_config() -> None:
    for config in (
        {"views": []},
        {"title": "Kitchen", "views": [{"title": "Radio", "cards": []}]},
        {"strategy": {"type": "original-states"}},
    ):
        safety.check_dashboard_config(config)
    for config, expected in (
        (None, "mapping"),
        (["views"], "mapping"),
        ({"title": "x"}, "views"),
        ({"views": {"a": 1}}, "list"),
        ({"views": ["x"]}, "views/0"),
        ({"strategy": "map"}, "strategy"),
        ({"strategy": {"options": {}}}, "strategy"),
    ):
        assert expected in _raises(safety.check_dashboard_config, config), config


if __name__ == "__main__":
    for name, func in list(globals().items()):
        if name.startswith("test_"):
            func()
            print(f"{name}: ok")
    print("ALL SAFETY TESTS PASSED")
