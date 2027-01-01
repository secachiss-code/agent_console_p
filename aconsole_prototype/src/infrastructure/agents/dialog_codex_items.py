"""Items of a Codex thread as entries of the conversation."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import detail, items, obj, text

_CHANGE = {"add": "+ создан", "delete": "− удалён", "update": "~ изменён"}


def changes_text(changes: list[JsonValue]) -> str:
    """A file change as a person reads it: the path, what happened, the diff."""
    parts: list[str] = []
    for value in changes:
        change = obj(value)
        kind = text(obj(change.get("kind")).get("type"))
        moved = text(obj(change.get("kind")).get("move_path"))
        head = f"{_CHANGE.get(kind, kind)} {text(change.get('path'))}"
        parts.append(head + (f" → {moved}" if moved else "") + "\n" + text(change.get("diff")))
    return "\n".join(parts)


def project_item(state: DialogState, item: dict[str, JsonValue], done: bool) -> None:
    kind, ident = text(item.get("type")), text(item.get("id"))
    if not ident or kind == "userMessage":
        return
    if kind == "reasoning" and not done:
        state.thinking()
    status = "completed" if done else "running"
    if kind in ("agentMessage", "plan"):
        value = text(item.get("text"))
        if value or ident not in state.entries:
            state.put(ident, "assistant", value, status=status)
    elif kind != "reasoning":
        name = text(item.get("tool")) or kind
        changes = items(item.get("changes"))
        content = (
            changes_text(changes)
            if changes
            else item.get("command") or item.get("arguments") or item
        )
        output = item.get("aggregatedOutput") or item.get("result") or item.get("error")
        state.put(
            ident,
            "tool",
            detail(content),
            name=name,
            status="failed" if item.get("status") in ("failed", "declined") else status,
            output=detail(output) if output is not None else "",
        )
