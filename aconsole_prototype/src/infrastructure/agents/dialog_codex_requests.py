"""Handle Codex App Server permission and input requests."""

from __future__ import annotations

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_provider import policy_decision
from infrastructure.agents.dialog_values import obj


async def server_request(
    dialog: PipeDialog, ident: JsonValue, method: str, params: dict[str, JsonValue]
) -> None:
    if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
        tool = "Bash" if method == "item/commandExecution/requestApproval" else "apply_patch"
        answer = await policy_decision("codex", tool, params)
        if answer not in ("allow", "deny"):
            answer = await dialog.ask(method, params, approval=True)
        result: JsonValue = {"decision": "accept" if answer == "allow" else "decline"}
    elif method == "item/permissions/requestApproval":
        answer = await dialog.ask(method, params, approval=True)
        result = {
            "permissions": params.get("permissions") if answer == "allow" else {},
            "scope": "turn",
        }
    elif method == "item/tool/requestUserInput":
        answer = await dialog.ask("Вопрос Codex", params)
        result = {"answers": obj(answer)}
    elif method == "mcpServer/elicitation/request":
        answer = await dialog.ask("Запрос MCP", params)
        result = {"action": "accept" if answer is not None else "decline", "content": answer}
    else:
        await dialog.write(
            {"id": ident, "error": {"code": -32601, "message": "Unsupported request"}}
        )
        return
    await dialog.write({"id": ident, "result": result})
