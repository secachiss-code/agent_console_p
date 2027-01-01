"""Tool calls and results of Claude Code as a person reads them."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_values import detail, obj, text


def tool_text(name: str, value: dict[str, JsonValue]) -> str:
    """The input of a Claude tool as a person reads it; JSON for the rest."""
    path = text(value.get("file_path")) or text(value.get("notebook_path"))
    if name == "Bash" and text(value.get("command")):
        return text(value.get("command"))
    if name == "Write" and path:
        return f"{path}\n{text(value.get('content'))}"
    if name == "Edit" and path:
        old, new = text(value.get("old_string")), text(value.get("new_string"))
        return (
            f"{path}\n"
            + "".join(f"-{line}\n" for line in old.splitlines())
            + "".join(f"+{line}\n" for line in new.splitlines())
        )
    if name in ("Agent", "Task") and text(value.get("prompt")):
        return f"{text(value.get('description'))}: {text(value.get('prompt'))}"
    if name in ("Read", "NotebookEdit") and path:
        return path
    for key in ("pattern", "url", "query"):
        if name in ("Grep", "Glob", "WebFetch", "WebSearch") and text(value.get(key)):
            return text(value.get(key)) + (
                f"  ({text(value.get('path'))})" if value.get("path") else ""
            )
    return detail(value)


def result_text(content: JsonValue) -> str:
    """A tool result is a string or a list of content blocks: show their text."""
    if not isinstance(content, list):
        return detail(content)
    parts = [
        text(row.get("text")) if row.get("type") == "text" else f"[{text(row.get('type'))}]"
        for value in content
        if (row := obj(value))
    ]
    return "\n".join(parts)[:16000]
