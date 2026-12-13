"""Close projects in tasks owned by the daemon, whatever happens to the request.

The entry keeps its slot and the path of its database until the SQLite thread
has ended. A caller may stop waiting; the closing goes on. While it lasts, the
log names the project, the stage, the queue depth and the running operation.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import final

from bootstrap.project_entry_dto import ProjectEntry, ProjectHooks, ProjectPhase

_LOG = logging.getLogger(__name__)
_REPORT_S = 5.0
_COMMANDS_S = 5.0
_RETRY_S = 0.5


@final
class ProjectClosing:
    def __init__(self, hooks: ProjectHooks, closed: Callable[[ProjectEntry], None]) -> None:
        """``closed`` runs once, when every resource of the entry is free."""
        self._hooks = hooks
        self._closed = closed

    def start(self, entry: ProjectEntry) -> asyncio.Task[None]:
        """Stop admitting work at once, without an await, and release the rest behind."""
        if entry.closing is None:
            entry.phase = ProjectPhase.CLOSING
            entry.closes_at = entry.closes_at_ms = None
            entry.closing_since = asyncio.get_running_loop().time()
            entry.stage = "connections"
            entry.closing = asyncio.create_task(
                self._watch(entry), name=f"close-{entry.project_id}")
            _ = self._hooks.revoke(entry.project_id)
            _ = self._hooks.changed()
        return entry.closing

    def describe(self, entry: ProjectEntry) -> str:
        writer = entry.workspace.writer()
        lasted = asyncio.get_running_loop().time() - entry.closing_since
        return (f"project {entry.project_id}: stage {entry.stage}, {lasted:.1f} s, "
                f"write queue {writer.depth if writer else 0}, "
                f"running {(writer.running if writer else '') or 'nothing'}")

    async def _watch(self, entry: ProjectEntry) -> None:
        work = asyncio.create_task(self._release(entry))
        while not (await asyncio.wait({work}, timeout=_REPORT_S))[0]:
            _LOG.warning("still closing %s", self.describe(entry))
        work.result()
        _LOG.info("closed %s", self.describe(entry))
        self._closed(entry)
        _ = self._hooks.changed()

    async def _release(self, entry: ProjectEntry) -> None:
        project, workspace = entry.project_id, entry.workspace
        entry.stage = "agents"
        try:
            await self._hooks.stop_agents(project)
        except Exception:
            _LOG.exception("could not stop the agents of project %s", project)
        entry.stage = "commands"
        loop = asyncio.get_running_loop()
        end = loop.time() + _COMMANDS_S
        while entry.commands and loop.time() < end:
            await asyncio.sleep(0.01)
        entry.stage = "services"
        try:
            await workspace.close_services()
        except Exception:
            _LOG.exception("could not stop the services of project %s", project)
        entry.stage = "database"
        while True:
            try:
                await workspace.close_database()
            except TimeoutError:
                continue
            except Exception:
                _LOG.exception("could not close the database of project %s", project)
            if workspace.writer() is None:
                return
            await asyncio.sleep(_RETRY_S)
