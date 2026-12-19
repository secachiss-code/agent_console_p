"""Codex App Server conversation adapter."""

from __future__ import annotations

import asyncio
from typing import final, override

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_codex_requests import server_request
from infrastructure.agents.dialog_codex_settings import load_efforts
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_state import DialogState, detail, items, obj, text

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


@final
class CodexDialog(PipeDialog):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.calls: dict[int, asyncio.Future[JsonValue]] = {}
        self.sequence = 0
        self.turn = ""
        self.default_efforts: dict[str, str] = {}

    async def call(self, method: str, params: dict[str, JsonValue]) -> JsonValue:
        self.sequence += 1
        ident = self.sequence
        future: asyncio.Future[JsonValue] = asyncio.get_running_loop().create_future()
        self.calls[ident] = future
        try:
            await self.write({"id": ident, "method": method, "params": params})
            # A CLI that exits never answers: stop waiting with its reason, not after 45 s.
            waits: set[asyncio.Future[JsonValue] | asyncio.Task[None]] = {future}
            if self.reader is not None:
                waits.add(self.reader)
            _ = await asyncio.wait(waits, timeout=45, return_when=asyncio.FIRST_COMPLETED)
            if future.done():
                return future.result()
            if self.reader is not None and self.reader.done():
                raise OSError(self.state.error or "Codex закрылся, не ответив")
            raise TimeoutError(f"Codex не ответил на {method}")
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
        self.state.effort = text(result.get("reasoningEffort"))
        self.state.modes = ["default", "plan"]
        try:
            async with asyncio.timeout(4):
                await load_efforts(
                    self.call, self.state, self.default_efforts, text(result.get("modelProvider"))
                )
        except ValueError, OSError, TimeoutError:
            pass
        self.state.save()

    @override
    def submit(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        self.background(self.run_turn(prompt, model, effort, mode))

    async def run_turn(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        params: dict[str, JsonValue] = {
            "threadId": self.state.provider_id,
            "input": [{"type": "text", "text": prompt, "text_elements": []}],
        }
        selected_model = model or self.state.model
        model_changed = selected_model != self.state.model
        resolved_effort = effort
        if effort == "" or (effort is None and model_changed):
            resolved_effort = self.default_efforts.get(selected_model) or None
        selected_mode = mode or self.state.mode
        if selected_mode and not selected_model:
            self.finish("Выберите модель для переключения режима Codex")
            return
        if selected_mode and selected_model:
            params["collaborationMode"] = {
                "mode": selected_mode,
                "settings": {
                    "model": selected_model,
                    "reasoning_effort": resolved_effort
                    if model_changed or effort is not None
                    else self.state.effort or self.default_efforts.get(selected_model),
                    "developer_instructions": None,
                },
            }
        else:
            if model:
                params["model"] = model
            if resolved_effort is not None:
                params["effort"] = resolved_effort
        try:
            result = obj(await self.call("turn/start", params))
            self.turn = text(obj(result.get("turn")).get("id"))
            if mode:
                self.state.mode = mode
            if model:
                self.state.model = model
            if effort is not None or model_changed:
                self.state.effort = effort or ""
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
            self.background(server_request(self, ident, method, params))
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
        elif method.startswith("item/reasoning/"):
            self.state.thinking()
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
        if kind == "reasoning" and not done:
            self.state.thinking()
        status = "completed" if done else "running"
        if kind in ("agentMessage", "plan"):
            value = text(item.get("text"))
            if value or ident not in self.state.entries:
                self.state.put(ident, "assistant", value, status=status)
        elif kind != "reasoning":
            name = text(item.get("tool")) or kind
            changes = items(item.get("changes"))
            content = (
                changes_text(changes)
                if changes
                else item.get("command") or item.get("arguments") or item
            )
            output = item.get("aggregatedOutput") or item.get("result") or item.get("error")
            self.state.put(
                ident,
                "tool",
                detail(content),
                name=name,
                status="failed" if item.get("status") in ("failed", "declined") else status,
                output=detail(output) if output is not None else "",
            )
