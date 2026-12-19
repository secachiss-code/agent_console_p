"""Claude Code streaming input/output conversation adapter."""

from __future__ import annotations

import asyncio
from typing import final, override

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_claude_control import control
from infrastructure.agents.dialog_claude_limits import save_limits, statusline_file
from infrastructure.agents.dialog_context import claude_context
from infrastructure.agents.dialog_pipe import PipeDialog
from infrastructure.agents.dialog_state import DialogState, detail, items, new_id, obj, text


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


@final
class ClaudeDialog(PipeDialog):
    def __init__(self, state: DialogState, command: tuple[str, ...], args: tuple[str, ...]) -> None:
        super().__init__(state, command, args)
        self.message = ""
        self.parts: dict[int, str] = {}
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

    def partial(self, event: dict[str, JsonValue]) -> None:
        kind = event.get("type")
        index = event.get("index")
        if kind == "message_start":
            self.message = text(obj(event.get("message")).get("id")) or new_id()
            self.parts.clear()
        elif kind == "content_block_start" and isinstance(index, int):
            if obj(event.get("content_block")).get("type") in ("thinking", "redacted_thinking"):
                self.state.thinking()
            self.block(self.message, index, obj(event.get("content_block")), running=True)
        elif kind == "content_block_delta" and isinstance(index, int):
            delta = obj(event.get("delta"))
            if delta.get("type") == "thinking_delta":
                self.state.thinking()
            elif delta.get("type") == "text_delta":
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

    def streamed(self, message: str, index: int, block: dict[str, JsonValue]) -> str:
        """The streamed entry of a final text block.

        Claude sends a final message per block, so its list position is not the stream index
        (thinking blocks come first in the stream).
        """
        value, prefix, running = text(block.get("text")), message + ":", ""
        for ident, row in self.state.entries.items():
            if not ident.startswith(prefix) or row.get("kind") != "assistant":
                continue
            if row.get("text") == value:
                return ident
            if row.get("status") == "running":
                running = running or ident
        return running or f"{message}:{index}"

    def block(
        self, message: str, index: int, block: dict[str, JsonValue], *, running: bool = False
    ) -> None:
        kind = block.get("type")
        if kind == "text":
            self.state.put(
                f"{message}:{index}" if running else self.streamed(message, index, block),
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
                "" if running else tool_text(text(block.get("name")), obj(block.get("input"))),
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
                output=result_text(block.get("content")),
            )
