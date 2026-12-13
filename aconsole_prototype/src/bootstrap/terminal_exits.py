"""Work that outlives a stopped CLI: its last usage read and the release of its helpers."""

from __future__ import annotations

import asyncio
from typing import final

from bootstrap.browser_terminal_entry import TerminalKey


@final
class TerminalExits:
    def __init__(self) -> None:
        self._tasks: dict[asyncio.Task[None], TerminalKey] = {}

    def add(self, task: asyncio.Task[None], key: TerminalKey) -> None:
        self._tasks[task] = key
        task.add_done_callback(lambda done: self._tasks.pop(done, None))

    def pending(self, project_id: str) -> bool:
        """A CLI of the project runs, or its exit is still being handled."""
        return any(project == project_id for project, _ in self._tasks.values())

    async def wait(self, project_id: str, session_id: str | None) -> None:
        """Let the project (or one session) finish before its database closes or changes."""
        tasks = [task for task, (project, session) in self._tasks.items()
                 if project == project_id and session_id in (None, session)]
        if tasks:
            _ = await asyncio.wait(tasks)

    async def finish_before(self, deadline: float) -> None:
        """Wait until the deadline, then give up what is left: the databases must close."""
        loop = asyncio.get_running_loop()
        while self._tasks and (left := deadline - loop.time()) > 0:
            _ = await asyncio.wait(tuple(self._tasks), timeout=left)
        for task in tuple(self._tasks):
            _ = task.cancel()
