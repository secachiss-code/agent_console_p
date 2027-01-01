"""Turn a CLI's native permission request into a CLI-neutral ``ToolRequest``.

Claude Code and Codex send the same hook document: ``tool_name``,
``tool_input`` and ``cwd``. OpenCode's service lists requests with an
``action`` and the ``resources`` it touches.
"""

from __future__ import annotations

import os
import re
import shlex

from contracts.project_tools import MCP_SERVER, TOOLS
from core.tools.json_text_parser import JsonValue
from domain.policies.approval_dto import ToolRequest
from domain.policies.approval_enums import ActionKind
from domain.policies.approval_paths import absolute
from infrastructure.agents.linked_paths import linked_targets, linked_words

_EDIT_TOOLS = frozenset(("edit", "multiedit", "write", "notebookedit", "apply_patch",
                         "applypatch", "patch"))
_READ_TOOLS = frozenset(("read", "glob", "grep", "ls", "list", "view", "external_directory"))
_SHELL_TOOLS = frozenset(("bash", "shell", "exec", "exec_command", "local_shell", "unified_exec"))
_WEB_TOOLS = frozenset(("webfetch", "websearch", "fetch", "web_search"))
# The agent's own bookkeeping. These tools touch no file, command or network by themselves.
_INTERNAL_TOOLS = frozenset((
    "todowrite", "todoread", "toolsearch", "exitplanmode", "enterplanmode", "askuserquestion",
    "task", "agent", "skill", "sendmessage", "bashoutput", "taskoutput", "taskstop", "killshell",
    "taskcreate", "taskget", "tasklist", "taskupdate", "update_plan", "request_user_input",
    "question", "plan_enter", "plan_exit"))
_QUESTION_TOOLS = frozenset(("askuserquestion", "request_user_input", "question"))
_OWN_TOOLS = frozenset(name for tool in TOOLS for name in (
    f"mcp__{MCP_SERVER}__{tool.name}", f"{MCP_SERVER}_{tool.name}"))
_PATH_KEYS = ("file_path", "notebook_path", "path", "filePath")
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+)$|^\*\*\* Move to: (.+)$",
                         re.MULTILINE)


def from_hook(agent: str, payload: dict[str, JsonValue], root: str) -> ToolRequest:
    tool = _text(payload.get("tool_name")) or "unknown"
    raw_input = payload.get("tool_input")
    data: dict[str, JsonValue] = raw_input if isinstance(raw_input, dict) else {}
    base = _folder(_text(payload.get("cwd")), root)
    kind = _kind(tool)
    command = _command(data.get("command"))
    patch = _text(data.get("patch")) or _text(data.get("input"))
    if command.startswith("*** Begin Patch") or (kind is ActionKind.EDIT and patch):
        return ToolRequest(agent, tool, ActionKind.EDIT,
                           paths=_seen(_patch_paths(command or patch, base), root), cwd=base)
    if kind is ActionKind.SHELL:
        folder = _text(data.get("workdir"))
        cwd = absolute(folder, base) if folder else base
        return ToolRequest(
            agent, tool, kind, command=command, cwd=cwd, linked=linked_words(command, cwd, root),
            recognized=bool(command), escalated=data.get("dangerouslyDisableSandbox") is True
            or data.get("sandbox_permissions") == "require_escalated")
    if kind in (ActionKind.EDIT, ActionKind.READ):
        paths = tuple(absolute(value, base) for key in _PATH_KEYS
                      if (value := _text(data.get(key))))
        detail = _text(data.get("pattern"))
        paths = _seen(paths or ((base,) if detail else ()), root)
        return ToolRequest(agent, tool, kind, paths=paths, detail=detail, cwd=base)
    detail = _text(data.get("url")) or _text(data.get("query")) or _text(data.get("description"))
    return ToolRequest(agent, tool, kind, detail=detail[:300], cwd=base,
                       recognized=isinstance(raw_input, dict),
                       internal=tool.lower() in _INTERNAL_TOOLS, own=tool in _OWN_TOOLS,
                       question=tool.lower() in _QUESTION_TOOLS)


def from_opencode(request: dict[str, JsonValue], root: str) -> ToolRequest:
    action = _text(request.get("action")) or "unknown"
    raw = request.get("resources")
    resources = tuple(item for item in raw if isinstance(item, str)) if isinstance(raw, list) \
        else ()
    kind = _kind(action)
    if kind is ActionKind.SHELL:
        command = " && ".join(resources)
        return ToolRequest("opencode", action, kind, command=command, cwd=root,
                           linked=linked_words(command, root, root), recognized=bool(resources))
    if kind in (ActionKind.EDIT, ActionKind.READ):
        paths = tuple(absolute(item, root) for item in resources if item and item != "*")
        return ToolRequest("opencode", action, kind, paths=_seen(paths, root), cwd=root)
    return ToolRequest("opencode", action, kind, detail=" ".join(resources)[:300], cwd=root,
                       internal=action.lower() in _INTERNAL_TOOLS, own=action in _OWN_TOOLS,
                       question=action.lower() in _QUESTION_TOOLS)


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


def _seen(paths: tuple[str, ...], root: str) -> tuple[str, ...]:
    """The named paths, and what they really point to when a link hides it."""
    return (*paths, *linked_targets(paths, root))


def _folder(cwd: str, root: str) -> str:
    """The working folder, spelled through ``root`` when both name the same place."""
    if not cwd:
        return root
    real, real_root = os.path.realpath(cwd), os.path.realpath(root)
    if real == real_root or real.startswith(real_root.rstrip("/") + "/"):
        return absolute(os.path.relpath(real, real_root), root)
    return absolute(cwd, root)


def _command(value: JsonValue) -> str:
    """Codex may send an argument list, usually ``["bash", "-lc", "<command>"]``."""
    if isinstance(value, list):
        words = [word for word in value if isinstance(word, str)]
        if len(words) == 3 and words[1] in ("-c", "-lc"):
            return words[2]
        return shlex.join(words) if len(words) == len(value) else ""
    return _text(value)


def _text(value: JsonValue) -> str:
    return value if isinstance(value, str) else ""
