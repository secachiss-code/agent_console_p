"""One short line about one JSON event of a headless CLI: what the agent does now.

Claude Code ``stream-json``, Codex ``exec --json`` and OpenCode ``run --format
json`` each describe tool calls and messages in their own shape; unknown
events give nothing.
"""

from __future__ import annotations

from typing import TypeGuard

_VERBS = {
    "read": "читает", "view": "читает", "edit": "правит", "multiedit": "правит",
    "write": "пишет", "patch": "правит", "apply_patch": "правит", "glob": "ищет файлы",
    "grep": "ищет в коде", "list": "смотрит каталог", "ls": "смотрит каталог",
    "bash": "команда", "shell": "команда", "todowrite": "план", "task": "подзадача",
}
_KEYS = ("file_path", "filePath", "path", "pattern", "command", "query")
_TEXT = 110


def describe(event: dict[str, object]) -> str | None:
    kind = event.get("type")
    part = _dict(event.get("part"))
    item = _dict(event.get("item"))
    if kind == "system" and event.get("subtype") == "init":
        return "сессия начата"
    if kind == "assistant":  # Claude Code
        lines = [_claude(block) for block in _list(_dict(event.get("message")).get("content"))]
        return "; ".join(line for line in lines if line) or None
    if kind in ("item.started", "item.completed"):  # Codex
        return _codex(item, done=kind == "item.completed")
    if kind == "turn.started":
        return "ход модели"
    if kind == "tool_use":  # OpenCode
        state = _dict(part.get("state"))
        return _tool(str(part.get("tool", "")), _dict(state.get("input")))
    if kind == "text" and part.get("text"):
        return _said(str(part.get("text")))
    if kind == "step_start":
        return "шаг модели"
    return None


def _claude(block: object) -> str | None:
    found = _dict(block)
    if found.get("type") == "tool_use":
        return _tool(str(found.get("name", "")), _dict(found.get("input")))
    if found.get("type") == "text" and found.get("text"):
        return _said(str(found.get("text")))
    return None


def _codex(item: dict[str, object], *, done: bool) -> str | None:
    kind = item.get("type")
    if kind == "command_execution" and not done:
        return f"команда: {str(item.get('command', ''))[:_TEXT]}"
    if kind == "file_change" and done:
        paths = [str(_dict(change).get("path", "")) for change in _list(item.get("changes"))]
        return f"правит {', '.join(_short(path) for path in paths)}"
    if kind == "reasoning" and done and item.get("text"):
        return f"думает: {_clip(str(item.get('text')))}"
    if kind == "agent_message" and done and item.get("text"):
        return _said(str(item.get("text")))
    if kind == "mcp_tool_call" and not done:
        return f"инструмент {item.get('tool', '')}"
    return None


def _tool(name: str, arguments: dict[str, object]) -> str:
    verb = _VERBS.get(name.lower(), name)
    target = next((str(arguments[key]) for key in _KEYS if arguments.get(key)), "")
    return f"{verb} {_short(target)}".strip()


def _said(text: str) -> str:
    return f"пишет ответ: {_clip(text)}"


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= _TEXT else text[:_TEXT - 1] + "…"


def _short(path: str) -> str:
    """The end of a long path; the work copy lives in a temporary folder."""
    marker = path.find("aconsole-fix-")
    if marker >= 0:
        path = path[marker:].partition("/")[2]
    return path if len(path) <= 70 else "…" + path[-69:]


def _dict(value: object) -> dict[str, object]:
    return value if _is_dict(value) else {}


def _list(value: object) -> list[object]:
    return value if _is_list(value) else []


def _is_dict(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)
