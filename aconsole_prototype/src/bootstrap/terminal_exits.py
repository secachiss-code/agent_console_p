"""Work that outlives a stopped CLI: its last usage read and the release of its helpers."""

from __future__ import annotations

import asyncio
from typing import final


@final
class TerminalExits:
    def __init__(self) -> None:
        self._tasks: dict[asyncio.Task[None], tuple[str, str]] = {}

    def add(self, task: asyncio.Task[None], project_id: str, session_id: str) -> None:
        self._tasks[task] = (project_id, session_id)
        task.add_done_callback(lambda done: self._tasks.pop(done, None))

    async def wait(self, project_id: str, session_id: str | None) -> None:
        """Let the project (or one session) finish before its database closes or changes."""
        await self._wait([task for task, (project, session) in self._tasks.items()
                          if project == project_id and session_id in (None, session)], None)

    async def wait_before(self, deadline: float) -> None:
        left = deadline - asyncio.get_running_loop().time()
        await self._wait(list(self._tasks), max(0.0, left))

    async def _wait(self, tasks: list[asyncio.Task[None]], timeout: float | None) -> None:
        if tasks:
            _ = await asyncio.wait(tasks, timeout=timeout)
