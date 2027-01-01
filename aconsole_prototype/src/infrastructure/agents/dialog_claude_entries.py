"""Turn streamed and final blocks of Claude Code into entries of the conversation."""

from __future__ import annotations

from typing import final

from core.tools.json_text_parser import JsonValue
from infrastructure.agents.dialog_claude_text import result_text, tool_text
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import new_id, obj, text


@final
class ClaudeEntries:
    def __init__(self, state: DialogState) -> None:
        self.state = state
        self.message = ""
        """The id of the message that is streamed now."""
        self.parts: dict[int, str] = {}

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
