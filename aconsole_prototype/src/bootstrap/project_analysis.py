"""Index, checks and readers of one open project, started and stopped together."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec

from application.interfaces.outbound import project_state_protocol as port
from application.use_cases.read_project_state import ReadProjectState
from bootstrap.analysis_coordinator import AnalysisCoordinator
from bootstrap.extension_services import ExtensionServices
from bootstrap.finding_snippet import read_snippet
from contracts.finding_group_dto import Snippet, SnippetQuery
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.index.project_indexer_dto import IndexState
from infrastructure.persistence import analysis_reads as reads
from infrastructure.persistence import state_fact_reads as facts
from infrastructure.persistence.finding_groups import read_groups
from infrastructure.persistence.finding_reads import file_findings, read_findings
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.session_baseline_store import capture_baseline
from infrastructure.persistence.session_marks import find_baseline

_NOTICE_S = 0.25
_BASELINE_WAIT_S = 5.0
_RUNS = 200
_FILE_FINDINGS = 500  # more than an answer of 32 KiB can hold


def skipped_inside(root: Path, folder: Path) -> frozenset[str]:
    """The installed extensions, when they live strictly inside the project, stay out of it."""
    try:
        relative = folder.resolve().relative_to(root.resolve())
    except ValueError:
        return frozenset()
    return frozenset({relative.as_posix()}) if relative.parts else frozenset()


@final
class ProjectAnalysis:
    """Serves ``IProjectStateSource``; ``notify`` tells the browser to read again."""

    def __init__(
        self, root: Path, resources: ProjectResources, extensions: ExtensionServices,
        notify: Callable[[], object],
    ) -> None:
        self._root = root
        self._resources = resources
        self._extensions = extensions
        self._notify = notify
        self._notice: asyncio.TimerHandle | None = None
        self.queue = AnalysisCoordinator(
            resources.project_id, resources.writer, extensions.runner(root), extensions.slots,
            self._changed)
        self.indexer = ProjectIndexer(
            resources.project_id, root, resources.writer, published=self.queue.publish,
            pool=extensions.parsing, skip=skipped_inside(root, extensions.folder))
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

    async def summary(self, session_id: str | None) -> port.ProjectSummary:
        return await self._view(lambda connection, live: port.ProjectSummary(
            facts.read_facts(connection, live), facts.count_files(connection),
            facts.count_findings(connection), facts.compare_session(connection, session_id)))

    async def findings(
        self, session_id: str | None, chosen: port.FindingsFilter, *, after: int | None,
        limit: int,
    ) -> port.FindingsPart:
        def load(connection: sqlite3.Connection, live: facts.LiveState) -> port.FindingsPart:
            return port.FindingsPart(facts.read_facts(connection, live), *read_findings(
                connection, find_baseline(connection, session_id), chosen, after, limit))

        return await self._view(load)

    async def groups(
        self, session_id: str | None, chosen: port.FindingsFilter, by: str, parent: str, *,
        offset: int, limit: int,
    ) -> port.FindingGroups:
        def load(connection: sqlite3.Connection, live: facts.LiveState) -> port.FindingGroups:
            found = read_groups(connection, find_baseline(connection, session_id), chosen, by,
                                parent, offset, limit)
            return port.FindingGroups(facts.read_facts(connection, live), *found)

        return await self._view(load)

    async def snippet(self, query: SnippetQuery) -> Snippet:
        """Lines around a finding, from the file as it is on disk now."""
        path = query.path.removeprefix("./")

        def load(connection: sqlite3.Connection, _: facts.LiveState) -> tuple[str, str] | None:
            found = facts.find_record(connection, path)
            return None if found is None else (found[0].digest, found[0].state.value)

        record = await self._view(load)
        return await asyncio.to_thread(read_snippet, self._root, path, query, record)

    async def runs(self) -> port.RunHistory:
        return await self._view(lambda connection, live: port.RunHistory(
            facts.read_facts(connection, live), reads.recent_runs(connection, _RUNS),
            reads.blamed_runs(connection)))

    async def file(self, session_id: str | None, path: str) -> port.FileDetails:
        def load(connection: sqlite3.Connection, live: facts.LiveState) -> port.FileDetails:
            found = facts.find_record(connection, path)
            record, outdated = found or (None, False)
            return port.FileDetails(
                facts.read_facts(connection, live), record, outdated,
                reads.file_symbols(connection, path), reads.file_links(connection, path),
                facts.file_checks(connection, live.checks, path),
                file_findings(connection, find_baseline(connection, session_id), path,
                              _FILE_FINDINGS))

        return await self._view(load)

    async def _view[T](self, load: Callable[[sqlite3.Connection, facts.LiveState], T]) -> T:
        status, queue = self.indexer.status, self.queue
        live = facts.LiveState(
            checks=tuple(queue.checks[key] for key in sorted(queue.checks)),
            running=queue.running, observed_at_ms=status.checked_at_epoch_ms,
            planned_revision=queue.planned_revision if queue.settled else -1,
            indexing=status.state is IndexState.INDEXING,
            index_error=status.error if status.state is IndexState.FAILED else None)
        return await asyncio.to_thread(
            reads.consistent, self._resources.reads, lambda connection: load(connection, live))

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
