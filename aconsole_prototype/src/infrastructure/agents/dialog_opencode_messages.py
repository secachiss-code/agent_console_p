"""Replies of an OpenCode session as entries of the conversation."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import detail, items, obj, text


def project_messages(state: DialogState, page: dict[str, JsonValue]) -> None:
    for value in reversed(items(page.get("data"))):
        row = obj(value)
        ident = text(row.get("id"))
        if not ident or row.get("type") != "assistant":
            continue
        model = obj(row.get("model"))
        # Old replies name the model they used, not the one chosen for the next turn:
        # the context window below reports the current one.
        if model and not state.model:
            state.model = "/".join(
                filter(None, (text(model.get("providerID")), text(model.get("id"))))
            )
        for index, part in enumerate(items(row.get("content"))):
            block = obj(part)
            kind = block.get("type")
            if kind == "text":
                state.put(f"{ident}:{index}", "assistant", text(block.get("text")))
            elif kind == "tool":
                call = obj(block.get("state"))
                status = text(call.get("status"))
                state.put(
                    text(block.get("id")) or f"{ident}:{index}",
                    "tool",
                    detail(call.get("input")),
                    name=text(block.get("name")),
                    status="running"
                    if status in ("streaming", "running")
                    else "failed"
                    if status == "error"
                    else "completed",
                    output=detail(call.get("content") or call.get("error")),
                )
