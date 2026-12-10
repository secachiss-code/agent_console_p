"""Turn a CLI's native permission request into a CLI-neutral ``ToolRequest``.

Claude Code and Codex send the same hook document: ``tool_name``,
``tool_input`` and ``cwd``. OpenCode's service lists requests with an
``action`` and the ``resources`` it touches.
"""

from __future__ import annotations

import re

from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import ToolRequest
from domain.policies.approval_enums import ActionKind
from domain.policies.approval_paths import absolute

_EDIT_TOOLS = frozenset(("edit", "multiedit", "write", "notebookedit", "apply_patch",
                         "applypatch", "patch"))
_READ_TOOLS = frozenset(("read", "glob", "grep", "ls", "list", "view", "external_directory"))
_SHELL_TOOLS = frozenset(("bash", "shell", "exec", "exec_command", "local_shell", "unified_exec"))
_WEB_TOOLS = frozenset(("webfetch", "websearch", "fetch", "web_search"))
_PATH_KEYS = ("file_path", "notebook_path", "path", "filePath")
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$",
                         re.MULTILINE)


def from_hook(agent: str, payload: dict[str, JsonValue], root: str) -> ToolRequest:
    tool = _text(payload.get("tool_name")) or "unknown"
    raw_input = payload.get("tool_input")
    data: dict[str, JsonValue] = raw_input if isinstance(raw_input, dict) else {}
    base = _text(payload.get("cwd")) or root
    kind = _kind(tool)
    command = _text(data.get("command"))
    patch = _text(data.get("patch")) or _text(data.get("input"))
    if command.startswith("*** Begin Patch") or (kind is ActionKind.EDIT and patch):
        return ToolRequest(agent, tool, ActionKind.EDIT,
                           paths=_patch_paths(command or patch, base))
    if kind is ActionKind.SHELL:
        return ToolRequest(agent, tool, kind, command=command)
    if kind in (ActionKind.EDIT, ActionKind.READ):
        paths = tuple(absolute(value, base) for key in _PATH_KEYS
                      if (value := _text(data.get(key))))
        detail = _text(data.get("pattern"))
        return ToolRequest(agent, tool, kind, paths=paths or ((base,) if detail else ()),
                           detail=detail)
    detail = _text(data.get("url")) or _text(data.get("query")) or _text(data.get("description"))
    return ToolRequest(agent, tool, kind, detail=detail[:300])


def from_opencode(request: dict[str, JsonValue], root: str) -> ToolRequest:
    action = _text(request.get("action")) or "unknown"
    raw = request.get("resources")
    resources = tuple(item for item in raw if isinstance(item, str)) if isinstance(raw, list) \
        else ()
    kind = _kind(action)
    if kind is ActionKind.SHELL:
        return ToolRequest("opencode", action, kind, command=" && ".join(resources))
    if kind in (ActionKind.EDIT, ActionKind.READ):
        paths = tuple(absolute(item, root) for item in resources if item and item != "*")
        return ToolRequest("opencode", action, kind, paths=paths)
    return ToolRequest("opencode", action, kind, detail=" ".join(resources)[:300])


def _kind(tool: str) -> ActionKind:
    name = tool.lower()
    if name.startswith("mcp__") or name.startswith("mcp_"):
        return ActionKind.MCP
    if name in _SHELL_TOOLS:
        return ActionKind.SHELL
    if name in _EDIT_TOOLS:
        return ActionKind.EDIT
    if name in _READ_TOOLS:
        return ActionKind.READ
    if name in _WEB_TOOLS:
        return ActionKind.WEB
    return ActionKind.OTHER


def _patch_paths(patch: str, base: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _PATCH_FILE.finditer(patch):
        name = (match.group(1) or match.group(2) or "").strip()
        if name:
            found.append(absolute(name, base))
    return tuple(dict.fromkeys(found))


def _text(value: JsonValue) -> str:
    return value if isinstance(value, str) else ""
