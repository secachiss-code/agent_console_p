"""Keep the lines of a headless run from which its answer is read at the end."""

from __future__ import annotations

from collections import deque
from typing import final

from infrastructure.agents.headless_answer import dict_of

_COUNTED = frozenset(("result", "text", "error", "turn.failed", "turn.completed", "step_finish"))


@final
class AnswerLines:
    """The lines ``read_answer`` needs, without tool output; the oldest go beyond ``cap``."""

    def __init__(self, cap: int) -> None:
        self._cap = cap
        self._size = 0
        self._lines: deque[str] = deque()

    def add(self, event: dict[str, object], line: str) -> None:
        item = dict_of(event.get("item")) or {}
        if event.get("type") not in _COUNTED and item.get("type") != "agent_message":
            return
        self._lines.append(line)
        self._size += len(line)
        while self._size > self._cap and len(self._lines) > 1:
            self._size -= len(self._lines.popleft())

    def text(self) -> str:
        return "\n".join(self._lines)
