"""Close the projects the browser has left, whatever happens to the request.

A switch is complete once the new project is published. Stopping the old one
takes longer and must outlive the browser connection that asked for it, so the
daemon owns that work: it runs in its own task, a later switch back waits for
it, and shutdown waits for it within the common deadline.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import final

from bootstrap.browser_workspace import BrowserWorkspace

type StopSessions = Callable[[str], Awaitable[None]]

_LOG = logging.getLogger(__name__)
_CLOSE_S = 5.0


@final
class ProjectReleases:
    def __init__(self, stop_sessions: StopSessions) -> None:
        self._stop_sessions = stop_sessions
        self._tasks: dict[asyncio.Task[None], str] = {}

    def start(self, workspace: BrowserWorkspace, *, stop_agents: bool) -> asyncio.Task[None]:
        task = asyncio.create_task(self._release(workspace, stop_agents))
        self._tasks[task] = workspace.project_id
        task.add_done_callback(lambda done: self._tasks.pop(done, None))
        return task

    async def wait(self, project_id: str) -> None:
        """Let an earlier release of ``project_id`` finish; cancelling this does not stop it."""
        tasks = [task for task, project in self._tasks.items() if project == project_id]
        if tasks:
            _ = await asyncio.wait(tasks)

    async def close_before(self, deadline: float) -> None:
        tasks = tuple(self._tasks)
        if not tasks:
            return
        late: list[asyncio.Task[None]] = []
        try:
            left = deadline - asyncio.get_running_loop().time()
            _ = await asyncio.wait(tasks, timeout=max(0.0, left))
        finally:
            late = [task for task in tasks if not task.done()]
            for task in late:
                _ = task.cancel()
            _ = await asyncio.gather(*late, return_exceptions=True)
        if late:
            raise TimeoutError("a project was still closing at the shutdown deadline")

    async def _release(self, workspace: BrowserWorkspace, stop_agents: bool) -> None:
        """The switch has already happened, so a failed cleanup is only logged."""
        try:
            if stop_agents:
                await self._stop_sessions(workspace.project_id)
        except Exception:
            _LOG.exception("could not stop the agents of project %s", workspace.project_id)
        finally:
            try:
                await workspace.close_before(asyncio.get_running_loop().time() + _CLOSE_S)
            except Exception:
                _LOG.exception("could not close project %s", workspace.project_id)
