"""The agent topology for the dashboard's agent pane: Oni, its subagents, and every tool grouped by toolbox.

Tool names come from the real ``register()`` functions (recorded against a stand-in server), so a new tool
shows up in the graph without anyone editing a list. Node ids equal the names that appear on ``tool_use``
events, which is how the dashboard lights the right node.
"""

from __future__ import annotations

import logging
from typing import Any
from unittest.mock import MagicMock

from oni.policy import RESEARCH_TOOLS, WEB_ONI_TOOLS, WEB_PREFIX

log = logging.getLogger(__name__)

PREFIX = "mcp__oni__"
BUILTINS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep"]
SUBAGENTS: list[dict[str, Any]] = [{"id": "researcher", "label": "researcher", "tools": list(RESEARCH_TOOLS)}]


class _Recorder:
    """Stands in for the MCP server while a module registers its tools."""

    def __init__(self) -> None:
        self.tools: list[tuple[str, str]] = []

    def tool(self, *args: Any, **kwargs: Any):
        def deco(fn):
            doc = (fn.__doc__ or "").strip().split("\n\n")[0].replace("\n", " ")
            self.tools.append((fn.__name__, " ".join(doc.split())[:160]))
            return fn

        return deco


def _toolboxes() -> list[tuple[str, list[tuple[str, str]]]]:
    from oni.tools.server import MODULES  # imported lazily: it pulls in every tool module

    boxes = []
    for module in MODULES:
        rec = _Recorder()
        try:
            module.register(rec, MagicMock())
        except Exception:
            log.warning("could not list every tool of %s", module.__name__, exc_info=True)
        if rec.tools:
            boxes.append((module.__name__.rsplit(".", 1)[-1].removesuffix("_tools"), rec.tools))
    return boxes


def build_agent_graph() -> dict[str, Any]:
    nodes: list[dict[str, Any]] = [{"id": "oni", "kind": "supervisor", "label": "Oni", "group": "oni"}]
    links: list[list[str]] = []

    nodes.append({"id": "box:builtin", "kind": "toolbox", "label": "built-in", "group": "builtin"})
    links.append(["oni", "box:builtin"])
    for name in BUILTINS:
        nodes.append({"id": name, "kind": "tool", "label": name, "group": "builtin"})
        links.append(["box:builtin", name])

    for box, tools in _toolboxes():
        nodes.append({"id": f"box:{box}", "kind": "toolbox", "label": box, "group": box})
        links.append(["oni", f"box:{box}"])
        for name, doc in tools:
            if name in WEB_ONI_TOOLS:  # the researcher's, below
                continue
            nodes.append({"id": PREFIX + name, "kind": "tool", "label": name, "group": box, "doc": doc})
            links.append([f"box:{box}", PREFIX + name])

    for sub in SUBAGENTS:
        nodes.append({"id": sub["id"], "kind": "subagent", "label": sub["label"], "group": sub["id"]})
        links.append(["oni", sub["id"]])
        for name in sub["tools"]:
            nodes.append({"id": f"{sub['id']}:{name}", "kind": "tool", "label": name.removeprefix(WEB_PREFIX), "group": sub["id"], "tool_name": name})
            links.append([sub["id"], f"{sub['id']}:{name}"])
    return {"nodes": nodes, "links": links}
