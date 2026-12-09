"""Long-lived services of one selected workspace: project root, code index, token usage."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import final

from application.use_cases.record_token_usage import RecordTokenUsage
from application.use_cases.token_usage_event import TokenUsageEvent
from bootstrap.settings_lease import SettingsLease
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.usage_log_dto import UsageLogSource
from infrastructure.agents.usage_log_reader import UsageLogReader
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.token_usage_telemetry import SqliteTokenUsageTelemetry
from infrastructure.persistence.usage_source_store import load_sources


@dataclass(frozen=True, slots=True)
class _Access:
    project_id: str

    @property
    def project_ids(self) -> frozenset[str]:
        return frozenset({self.project_id})


@final
class WorkspaceServices:
    def __init__(
        self, project_id: str, roots: ProjectRegistryStore, settings: SettingsLease,
    ) -> None:
        self._project = project_id
        self._roots = roots
        self._settings = settings
        self._reader = UsageLogReader()
        self._usage_lock = asyncio.Lock()
        self._indexer: tuple[ProjectResources, ProjectIndexer] | None = None

    def root(self) -> Path:
        """The project directory saved in the registry (state lives elsewhere)."""
        return Path(self._roots.find(_Access(self._project), self._project).root_path)

    def indexer(self, resources: ProjectResources) -> ProjectIndexer:
        """The indexer bound to the currently published project resources."""
        if self._indexer is None or self._indexer[0] is not resources:
            indexer = ProjectIndexer(self._project, self.root(), resources.writer)
            self._indexer = (resources, indexer)
        return self._indexer[1]

    async def sync_usage(self, resources: ProjectResources, session_id: str | None) -> int:
        """Record new provider usage of one session (or the project); return new facts."""
        async with self._usage_lock:
            sources = load_sources(self._settings.connection, self._project, session_id)
            if not sources:
                return 0
            events = await asyncio.to_thread(self._read, sources)
            record = RecordTokenUsage(SqliteTokenUsageTelemetry(resources.writer, resources.reads))
            inserted = 0
            for event in events:
                try:
                    result = await record.execute(self._project, event)
                except AconsoleError:
                    continue
                inserted += int(result.inserted)
            return inserted

    async def close(self) -> None:
        if self._indexer is not None:
            await self._indexer[1].close()

    def _read(self, sources: tuple[UsageLogSource, ...]) -> list[TokenUsageEvent]:
        return [event for source in sources for event in self._reader.read(source, self._project)]
