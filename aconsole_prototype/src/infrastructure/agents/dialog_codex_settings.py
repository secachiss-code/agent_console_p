"""Model selection and collaboration settings for the Codex App Server."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import items, obj, text


async def load_efforts(
    call: Callable[[str, dict[str, JsonValue]], Awaitable[JsonValue]],
    state: DialogState,
    defaults: dict[str, str],
    provider: str,
) -> None:
    params: dict[str, JsonValue] = {"includeHidden": True}
    if provider:
        params["modelProvider"] = provider
    while True:
        result = obj(await call("model/list", params))
        for value in items(result.get("data")):
            model = obj(value)
            levels = [
                level
                for row in items(model.get("supportedReasoningEfforts"))
                if (level := text(obj(row).get("reasoningEffort")))
            ]
            for name in {text(model.get("id")), text(model.get("model"))} - {""}:
                state.efforts[name] = levels
                defaults[name] = text(model.get("defaultReasoningEffort"))
        cursor = text(result.get("nextCursor"))
        if not cursor or cursor == params.get("cursor"):
            return
        params["cursor"] = cursor
