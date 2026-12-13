"""Index, checks and readers of one open project, started and stopped together."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec

from application.interfaces.outbound.project_state_protocol import FileDetails, ProjectState
from application.use_cases.read_project_state import ReadProjectState
from bootstrap.analysis_coordinator import AnalysisCoordinator
from bootstrap.extension_services import ExtensionServices
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.persistence import analysis_reads as reads
from infrastructure.persistence.analysis_queue_store import load_targets
from infrastructure.persistence.file_inventory_store import (
    counters,
    load_inventory,
    outdated_paths,
)
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.session_baseline_store import capture_baseline, load_baseline

_NOTICE_S = 0.25
_BASELINE_WAIT_S = 5.0
_RUNS = 200


@final
class ProjectAnalysis:
    """Serves ``IProjectStateSource``; ``notify`` tells the browser to read again."""

    def __init__(
        self, root: Path, resources: ProjectResources, extensions: ExtensionServices,
        notify: Callable[[], object],
    ) -> None:
        self._resources = resources
        self._extensions = extensions
        self._notify = notify
        self._notice: asyncio.TimerHandle | None = None
        self.queue = AnalysisCoordinator(
            resources.project_id, resources.writer, extensions.runner(root), extensions.slots,
            self._changed)
        self.indexer = ProjectIndexer(
            resources.project_id, root, resources.writer, published=self.queue.publish,
            budget=extensions.parsing)
        self.read = ReadProjectState(self, lambda value: len(msgspec.json.encode(value)))
        self._unlisten = extensions.listen(self._configure)

    @property
    def busy(self) -> bool:
        """Checks that run, wait for a slot or are ready to start, and changed files."""
        return self.queue.busy or self.indexer.status.state is IndexState.INDEXING

    def start(self) -> None:
        """Watch the files and run the enabled checks until ``close``."""
        if not self.indexer.watching:
            self._configure()
            self.indexer.watch()

    async def close(self) -> None:
        self._unlisten()
        if self._notice is not None:
            self._notice.cancel()
        await self.queue.close()
        await self.indexer.close()

    async def begin_session(self, session_id: str, *, reset: bool = False) -> None:
        """Save what the session starts from, once; ``reset`` takes the present state anew.

        The saved reports may predate edits made while AConsole was closed, so
        without an up-to-date index no report counts as a base.
        """
        self.start()
        try:
            async with asyncio.timeout(_BASELINE_WAIT_S):
                _ = await asyncio.shield(self.indexer.refresh(full=False))
                while not self.queue.settled:
                    await asyncio.sleep(0.02)
            tools = self.queue.tools()
        except TimeoutError:
            tools = {}
        if await self._resources.writer.submit(lambda connection: capture_baseline(
                connection, session_id, tools, replace=reset)):
            self._changed()

    async def state(self, session_id: str | None) -> ProjectState:
        status = self.indexer.status
        queue = self.queue
        checks = tuple(queue.checks[key] for key in sorted(queue.checks))
        running, settled, planned = queue.running, queue.settled, queue.planned_revision

        def load(connection: sqlite3.Connection) -> ProjectState:
            revision, state_seq = counters(connection)
            targets = load_targets(connection)
            return ProjectState(
                revision=revision, state_seq=state_seq,
                observed_at_ms=status.checked_at_epoch_ms,
                updating=not settled or planned != revision
                or status.state is IndexState.INDEXING,
                index_error=status.error if status.state is IndexState.FAILED else None,
                files=load_inventory(connection), checks=checks, running=running,
                targets=tuple(targets.values()), findings=reads.current_findings(connection),
                runs=reads.recent_runs(connection, _RUNS),
                baseline=load_baseline(connection, session_id) if session_id else None)

        return await asyncio.to_thread(reads.consistent, self._resources.reads, load)

    async def file(self, path: str) -> FileDetails:
        def load(connection: sqlite3.Connection) -> FileDetails:
            return FileDetails(path in outdated_paths(connection),
                               reads.file_symbols(connection, path),
                               reads.file_links(connection, path))

        return await asyncio.to_thread(reads.consistent, self._resources.reads, load)

    def _configure(self) -> None:
        self.queue.configure(self._extensions.manage.enabled(self._resources.project_id))
        self._changed()

    def _changed(self) -> None:
        """Many changes in a row make one notice."""
        if self._notice is None:
            self._notice = asyncio.get_running_loop().call_later(_NOTICE_S, self._send)

    def _send(self) -> None:
        self._notice = None
        _ = self._notify()
