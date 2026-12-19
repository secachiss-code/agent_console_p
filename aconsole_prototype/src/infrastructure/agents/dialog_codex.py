"""Codex App Server conversation adapter."""

from __future__ import annotations

import asyncio
from typing import final, override

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_provider import policy_decision
from infrastructure.agents.dialog_state import DialogState, detail, obj, text


@final
class CodexDialog(PipeDialog):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.calls: dict[int, asyncio.Future[JsonValue]] = {}
        self.sequence = 0
        self.turn = ""

    async def call(self, method: str, params: dict[str, JsonValue]) -> JsonValue:
        self.sequence += 1
        ident = self.sequence
        future: asyncio.Future[JsonValue] = asyncio.get_running_loop().create_future()
        self.calls[ident] = future
        try:
            await self.write({"id": ident, "method": method, "params": params})
            return await asyncio.wait_for(future, 45)
        finally:
            _ = self.calls.pop(ident, None)

    @override
    async def start(self) -> None:
        await self.open(("app-server", *self.args))
        _ = await self.call(
            "initialize",
            {
                "clientInfo": {"name": "aconsole", "version": "1"},
                "capabilities": {"experimentalApi": True},
            },
        )
        await self.write({"method": "initialized"})
        params: dict[str, JsonValue] = {}
        if self.state.provider_id:
            params["threadId"] = self.state.provider_id
            params["excludeTurns"] = True
        result = obj(await self.call("thread/resume" if params else "thread/start", params))
        self.state.provider_id = text(obj(result.get("thread")).get("id"))
        if not self.state.provider_id:
            raise ValueError("Codex did not open a thread")
        self.state.model = text(result.get("model")) or self.state.model
        self.state.save()

    @override
    async def send(self, ident: str, prompt: str, model: str) -> None:
        if not ident or not prompt or not self.state.ready or not self.state.prompt(ident, prompt):
            return
        self.background(self.run_turn(prompt, model))

    async def run_turn(self, prompt: str, model: str) -> None:
        params: dict[str, JsonValue] = {
            "threadId": self.state.provider_id,
            "input": [{"type": "text", "text": prompt, "text_elements": []}],
        }
        if model:
            params["model"] = model
        try:
            result = obj(await self.call("turn/start", params))
            self.turn = text(obj(result.get("turn")).get("id"))
            if model:
                self.state.model = model
                self.state.save()
        except (ValueError, OSError, TimeoutError) as error:
            self.finish(str(error))

    @override
    async def interrupt(self) -> None:
        if self.turn and self.state.busy:
            self.background(self.stop_turn())

    async def stop_turn(self) -> None:
        _ = await self.call(
            "turn/interrupt", {"threadId": self.state.provider_id, "turnId": self.turn}
        )

    @override
    async def event(self, event: dict[str, JsonValue]) -> None:
        method = text(event.get("method"))
        ident = event.get("id")
        params = obj(event.get("params"))
        if not method and isinstance(ident, int):
            future = self.calls.get(ident)
            if future is not None and not future.done():
                if "error" in event:
                    future.set_exception(ValueError(detail(event["error"])))
                else:
                    future.set_result(event.get("result"))
        elif method and ident is not None:
            self.background(self.server_request(ident, method, params))
        elif method == "item/agentMessage/delta":
            self.state.put(
                text(params.get("itemId")),
                "assistant",
                text(params.get("delta")),
                status="running",
                append=True,
            )
        elif method == "item/commandExecution/outputDelta":
            item_id = text(params.get("itemId"))
            row = self.state.entries.get(item_id, {})
            if row:
                self.state.put(
                    item_id,
                    "tool",
                    text(row.get("text")),
                    name=text(row.get("name")),
                    status="running",
                    output=text(row.get("output")) + text(params.get("delta")),
                )
        elif method in ("item/started", "item/completed"):
            self.project_item(obj(params.get("item")), method.endswith("completed"))
        elif method == "turn/started":
            self.turn = text(obj(params.get("turn")).get("id"))
        elif method == "turn/completed":
            turn = obj(params.get("turn"))
            self.finish(
                detail(turn.get("error"))
                if turn.get("error")
                else "Остановлено"
                if turn.get("status") == "interrupted"
                else ""
            )
        elif method == "thread/tokenUsage/updated":
            usage = obj(params.get("tokenUsage"))
            window, total = (
                usage.get("modelContextWindow"),
                obj(usage.get("last")).get("totalTokens"),
            )
            if isinstance(window, (int, float)) and window > 0 and isinstance(total, (int, float)):
                self.state.context = min(100, 100 * total / window)
                self.state.save()

    def project_item(self, item: dict[str, JsonValue], done: bool) -> None:
        kind, ident = text(item.get("type")), text(item.get("id"))
        if not ident or kind == "userMessage":
            return
        status = "completed" if done else "running"
        if kind in ("agentMessage", "plan"):
            value = text(item.get("text"))
            if value or ident not in self.state.entries:
                self.state.put(ident, "assistant", value, status=status)
        elif kind != "reasoning":
            name = text(item.get("tool")) or kind
            content = item.get("command") or item.get("changes") or item.get("arguments") or item
            output = item.get("aggregatedOutput") or item.get("result") or item.get("error")
            self.state.put(
                ident,
                "tool",
                detail(content),
                name=name,
                status="failed" if item.get("status") == "failed" else status,
                output=detail(output) if output is not None else "",
            )

    async def server_request(
        self, ident: JsonValue, method: str, params: dict[str, JsonValue]
    ) -> None:
        if method in ("item/commandExecution/requestApproval", "item/fileChange/requestApproval"):
            tool = "Bash" if method == "item/commandExecution/requestApproval" else "apply_patch"
            answer = await policy_decision("codex", tool, params)
            if answer not in ("allow", "deny"):
                answer = await self.ask(method, params, approval=True)
            result: JsonValue = {"decision": "accept" if answer == "allow" else "decline"}
        elif method == "item/permissions/requestApproval":
            answer = await self.ask(method, params, approval=True)
            result = {
                "permissions": params.get("permissions") if answer == "allow" else {},
                "scope": "turn",
            }
        elif method == "item/tool/requestUserInput":
            answer = await self.ask("Вопрос Codex", params)
            result = {"answers": obj(answer)}
        elif method == "mcpServer/elicitation/request":
            answer = await self.ask("Запрос MCP", params)
            result = {"action": "accept" if answer is not None else "decline", "content": answer}
        else:
            await self.write(
                {"id": ident, "error": {"code": -32601, "message": "Unsupported request"}}
            )
            return
        await self.write({"id": ident, "result": result})
