"""Check that what users see covers every tool. Needs only Python: python tests/test_docs.py

It can't tell whether the text is right or complete. See the docs rule in CLAUDE.md.
"""

import ast
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parent.parent
COMPONENT = ROOT / "custom_components" / "mcp_config_editor"
PREFIX = "mcp_config_editor__"

# The words that show a module's tools are covered. A new module with tools needs
# a line here. An empty tuple means the tool table is enough.
TOPICS: dict[str, tuple[str, ...]] = {
    "llm.py": ("script", "automation", "scene", "backup"),
    "dashboards.py": ("dashboard",),
    "helpers.py": ("helper",),
    "music_assistant.py": ("music assistant",),
    "marketplace.py": ("marketplace",),
    "discovery.py": ("discovered device",),
    "sounds.py": ("chime",),
    "feedback.py": (),  # Described under "Ideas and feedback"
}


def _tools() -> dict[str, set[str]]:
    """Return the names of the tools each module defines."""
    found: dict[str, set[str]] = {}
    for path in COMPONENT.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.ClassDef):
                continue
            for item in node.body:
                if (
                    isinstance(item, ast.Assign)
                    and isinstance(item.value, ast.Constant)
                    and str(item.value.value).startswith(PREFIX)
                ):
                    found.setdefault(path.name, set()).add(item.value.value)
    return found


def _between(text: str, start: str, end: str) -> str:
    assert start in text and end in text, f"README.md: '{start}' or '{end}' is gone; update this test"
    return text.split(start, 1)[1].split(end, 1)[0]


def _places() -> dict[str, str]:
    """Return the texts that must mention every topic."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    svg = (ROOT / "docs/assets/how-it-works.svg").read_text(encoding="utf-8")
    strings = json.loads((COMPONENT / "translations/en.json").read_text(encoding="utf-8"))
    return {
        "README.md, intro": _between(readme, "</h3>", "## ✨ Features"),
        "README.md, feature cards": _between(readme, "## ✨ Features", "## 🧭 How it works"),
        "README.md, Things to ask": _between(readme, "## 💬 Things to ask", "## ❓ FAQ"),
        "README.md, how-it-works alt text": re.search(r'how-it-works\.svg"[^>]*alt="([^"]*)"', readme)[1],
        # Only the visible text, not the description
        "docs/assets/how-it-works.svg": re.sub(r"<[^>]*>", "", " ".join(re.findall(r"<text.*?</text>", svg))),
        "translations/en.json, setup dialog": strings["config"]["step"]["user"]["description"],
    }


def test_tool_table_matches_code() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    rows = re.findall(rf"^\| `({PREFIX}\w+)` \|", readme, re.MULTILINE)
    tools = set().union(*_tools().values())
    assert tools, "no tools found; update this test"
    assert len(rows) == len(set(rows)), "a tool is in the README table twice"
    assert set(rows) == tools, (
        f"README tool table: missing {sorted(tools - set(rows))}, no longer exist {sorted(set(rows) - tools)}"
    )


def test_every_tool_module_has_topics() -> None:
    assert set(_tools()) == set(TOPICS), (
        f"TOPICS doesn't match the modules with tools: {sorted(set(_tools()) ^ set(TOPICS))}"
    )


def test_topics_covered_everywhere() -> None:
    missing = [
        f"{place}: nothing about '{word}'"
        for place, text in _places().items()
        for words in TOPICS.values()
        for word in words
        if word not in text.lower()
    ]
    assert not missing, "\n".join(missing)


if __name__ == "__main__":
    for name, test in list(globals().items()):
        if name.startswith("test_"):
            test()
            print("ok", name)
