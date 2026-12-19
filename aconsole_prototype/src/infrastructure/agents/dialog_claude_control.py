"""Handle Claude Code streaming permission and input requests."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_provider import policy_decision
from infrastructure.agents.dialog_state import obj, text


async def control(dialog: PipeDialog, event: dict[str, JsonValue]) -> None:
    request = obj(event.get("request"))
    ident = event.get("request_id")
    if request.get("subtype") == "can_use_tool":
        tool = text(request.get("tool_name"))
        original = obj(request.get("input"))
        if tool == "AskUserQuestion":
            answer = await dialog.ask(tool, original)
            response: JsonValue = {
                "behavior": "allow",
                "updatedInput": {**original, "answers": obj(answer)},
            }
        else:
            answer = await policy_decision("claude", tool, original)
            if answer not in ("allow", "deny"):
                answer = await dialog.ask(tool, original, approval=True)
            response = (
                {"behavior": "allow", "updatedInput": original}
                if answer == "allow"
                else {"behavior": "deny", "message": "Denied in AConsole"}
            )
        await dialog.write(
            {
                "type": "control_response",
                "response": {"subtype": "success", "request_id": ident, "response": response},
            }
        )
    else:
        await dialog.write(
            {
                "type": "control_response",
                "response": {
                    "subtype": "error",
                    "request_id": ident,
                    "error": "Unsupported control request",
                },
            }
        )
