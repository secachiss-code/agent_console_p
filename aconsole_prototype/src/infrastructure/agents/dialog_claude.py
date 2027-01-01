"""Claude Code streaming input/output conversation adapter."""

from __future__ import annotations

import asyncio
from typing import final, override

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_claude_control import control
from infrastructure.agents.dialog_claude_entries import ClaudeEntries
from infrastructure.agents.dialog_claude_limits import save_limits, statusline_file
from infrastructure.agents.dialog_context import claude_context
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import detail, items, new_id, obj, text


@final
class ClaudeDialog(PipeDialog):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.shown = ClaudeEntries(state)
        self.last_usage: dict[str, JsonValue] = {}
        self.settings: dict[str, asyncio.Future[None]] = {}
        self.effort_applied: str | None = None
        # The name last asked for: an alias such as "haiku" comes back as the full model id.
        self.model_applied = ""
        # A turn stopped by the person ends as "interrupted", like a Codex turn.
        self.stopping = False
        self.limits = statusline_file(args)

    @override
    async def start(self) -> None:
        resume = ("--resume", self.state.provider_id) if self.state.provider_id else ()
        mode = ("--permission-mode", self.state.mode) if self.state.mode else ()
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
                *mode,
            )
        )
        self.state.efforts["*"] = ["low", "medium", "high", "xhigh", "max"]
        self.state.modes = ["default", "plan", "acceptEdits"]

    @override
    def submit(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        self.background(self.run_turn(prompt, model, effort, mode))

    async def run_turn(self, prompt: str, model: str, effort: str | None, mode: str) -> None:
        self.stopping = False
        try:
            if mode and mode != self.state.mode:
                await self.setting({"subtype": "set_permission_mode", "mode": mode})
                self.state.mode = mode
                self.state.save()
            if model and model not in (self.state.model, self.model_applied):
                await self.setting({"subtype": "set_model", "model": model})
                self.state.model = self.model_applied = model
                self.state.save()
            target = (self.state.effort or None) if effort is None else effort
            if target is not None and target != self.effort_applied:
                await self.setting(
                    {
                        "subtype": "apply_flag_settings",
                        "settings": {"effortLevel": target or None},
                    }
                )
                self.state.effort = self.effort_applied = target
                self.state.save()
            await self.write(
                {
                    "type": "user",
                    "message": {"role": "user", "content": [{"type": "text", "text": prompt}]},
                }
            )
        except (OSError, ValueError, TimeoutError) as error:
            self.finish(str(error))

    async def setting(self, request: dict[str, JsonValue]) -> None:
        ident = new_id()
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.settings[ident] = future
        try:
            await self.write({"type": "control_request", "request_id": ident, "request": request})
            await asyncio.wait_for(future, 10)
        except TimeoutError as error:
            raise ValueError("Claude Code не подтвердил настройку") from error
        finally:
            _ = self.settings.pop(ident, None)

    @override
    async def interrupt(self) -> None:
        self.stopping = self.state.busy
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
            self.shown.partial(obj(event.get("event")))
        elif kind in ("assistant", "user"):
            message = obj(event.get("message"))
            ident = text(message.get("id")) or self.shown.message or new_id()
            if kind == "assistant":
                self.state.model = text(message.get("model")) or self.state.model
                self.last_usage = obj(message.get("usage")) or self.last_usage
            for index, value in enumerate(items(message.get("content"))):
                block = obj(value)
                if kind == "assistant" or block.get("type") == "tool_result":
                    self.shown.block(ident, index, block)
        elif kind == "result":
            limit = obj(obj(event.get("modelUsage")).get(self.state.model)).get("contextWindow")
            self.state.context = claude_context(self.last_usage, limit)
            self.finish(
                detail(event.get("errors") or event.get("result"))
                if event.get("is_error") and not self.stopping
                else "Остановлено"
                if self.stopping
                else ""
            )
            self.stopping = False
        elif kind == "rate_limit_event" and self.limits is not None:
            try:
                save_limits(self.limits, obj(event.get("rate_limit_info")))
            except OSError:
                pass
        elif kind == "control_request":
            self.background(control(self, event))
        elif kind == "control_response":
            response = obj(event.get("response"))
            future = self.settings.get(text(response.get("request_id")))
            if future is not None and not future.done():
                if response.get("subtype") == "success":
                    future.set_result(None)
                else:
                    future.set_exception(ValueError(detail(response.get("error"))))
