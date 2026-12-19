"""Claude Code streaming input/output conversation adapter."""

from __future__ import annotations

from typing import final, override

from core.tools.json_text_parser import JsonValue
from infrastructure.agents import dialog_state
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_provider import policy_decision
from infrastructure.agents.dialog_state import DialogState, detail, items, new_id, obj, text


@final
class ClaudeDialog(PipeDialog):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.message = ""
        self.parts: dict[int, str] = {}
        self.last_usage: dict[str, JsonValue] = {}

    @override
    async def start(self) -> None:
        resume = ("--resume", self.state.provider_id) if self.state.provider_id else ()
        await self.open(
            (
                *self.args,
                "-p",
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--permission-prompt-tool",
                "stdio",
                *resume,
            )
        )

    @override
    async def send(self, ident: str, prompt: str, model: str) -> None:
        if not ident or not prompt or not self.state.ready or not self.state.prompt(ident, prompt):
            return
        try:
            if model and model != self.state.model:
                await self.write(
                    {
                        "type": "control_request",
                        "request_id": new_id(),
                        "request": {"subtype": "set_model", "model": model},
                    }
                )
            await self.write(
                {
                    "type": "user",
                    "message": {"role": "user", "content": [{"type": "text", "text": prompt}]},
                }
            )
        except OSError as error:
            self.finish(str(error))

    @override
    async def interrupt(self) -> None:
        await self.write(
            {"type": "control_request", "request_id": new_id(), "request": {"subtype": "interrupt"}}
        )

    @override
    async def event(self, event: dict[str, JsonValue]) -> None:
        kind = event.get("type")
        session = text(event.get("session_id"))
        if session and session != self.state.provider_id:
            self.state.provider_id = session
            self.state.save()
        if kind == "system" and event.get("subtype") == "init":
            self.state.model = text(event.get("model")) or self.state.model
            self.state.save()
        elif kind == "stream_event":
            self.partial(obj(event.get("event")))
        elif kind in ("assistant", "user"):
            message = obj(event.get("message"))
            ident = text(message.get("id")) or self.message or new_id()
            if kind == "assistant":
                self.state.model = text(message.get("model")) or self.state.model
                self.last_usage = obj(message.get("usage")) or self.last_usage
            for index, value in enumerate(items(message.get("content"))):
                block = obj(value)
                if kind == "assistant" or block.get("type") == "tool_result":
                    self.block(ident, index, block)
        elif kind == "result":
            limit = obj(obj(event.get("modelUsage")).get(self.state.model)).get("contextWindow")
            self.state.context = dialog_state.claude_context(self.last_usage, limit)
            self.finish(
                detail(event.get("errors") or event.get("result")) if event.get("is_error") else ""
            )
        elif kind == "control_request":
            self.background(self.control(event))

    def partial(self, event: dict[str, JsonValue]) -> None:
        kind = event.get("type")
        index = event.get("index")
        if kind == "message_start":
            self.message = text(obj(event.get("message")).get("id")) or new_id()
            self.parts.clear()
        elif kind == "content_block_start" and isinstance(index, int):
            self.block(self.message, index, obj(event.get("content_block")), running=True)
        elif kind == "content_block_delta" and isinstance(index, int):
            delta = obj(event.get("delta"))
            if delta.get("type") == "text_delta":
                self.state.put(
                    f"{self.message}:{index}",
                    "assistant",
                    text(delta.get("text")),
                    status="running",
                    append=True,
                )
            elif delta.get("type") == "input_json_delta" and index in self.parts:
                ident = self.parts[index]
                row = self.state.entries.get(ident, {})
                self.state.put(
                    ident,
                    "tool",
                    text(delta.get("partial_json")),
                    name=text(row.get("name")),
                    status="running",
                    append=True,
                )

    def block(
        self, message: str, index: int, block: dict[str, JsonValue], *, running: bool = False
    ) -> None:
        kind = block.get("type")
        if kind == "text":
            self.state.put(
                f"{message}:{index}",
                "assistant",
                text(block.get("text")),
                status="running" if running else "completed",
            )
        elif kind == "tool_use":
            ident = text(block.get("id")) or f"{message}:{index}"
            self.parts[index] = ident
            self.state.put(
                ident,
                "tool",
                "" if running else detail(block.get("input")),
                name=text(block.get("name")),
                status="running",
            )
        elif kind == "tool_result":
            ident = text(block.get("tool_use_id"))
            old = self.state.entries.get(ident, {})
            self.state.put(
                ident,
                "tool",
                text(old.get("text")),
                name=text(old.get("name")),
                status="failed" if block.get("is_error") else "completed",
                output=detail(block.get("content")),
            )

    async def control(self, event: dict[str, JsonValue]) -> None:
        request = obj(event.get("request"))
        ident = event.get("request_id")
        if request.get("subtype") == "can_use_tool":
            tool = text(request.get("tool_name"))
            original = obj(request.get("input"))
            if tool == "AskUserQuestion":
                answer = await self.ask(tool, original)
                response: JsonValue = {
                    "behavior": "allow",
                    "updatedInput": {**original, "answers": obj(answer)},
                }
            else:
                answer = await policy_decision("claude", tool, original)
                if answer not in ("allow", "deny"):
                    answer = await self.ask(tool, original, approval=True)
                response = (
                    {"behavior": "allow", "updatedInput": original}
                    if answer == "allow"
                    else {"behavior": "deny", "message": "Denied in AConsole"}
                )
            await self.write(
                {
                    "type": "control_response",
                    "response": {"subtype": "success", "request_id": ident, "response": response},
                }
            )
        else:
            await self.write(
                {
                    "type": "control_response",
                    "response": {
                        "subtype": "error",
                        "request_id": ident,
                        "error": "Unsupported control request",
                    },
                }
            )
