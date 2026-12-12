"""Long-lived services of one selected workspace: project root, code index, token usage."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import final

from bootstrap.settings_lease import SettingsLease
from bootstrap.usage_collector import UsageCollector
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.persistence.browser_setup_store import list_projects
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.project_state_location import saved_state_path
from infrastructure.persistence.visible_projects_dto import VisibleProject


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
        state_dir: Path | None,
    ) -> None:
        self._project = project_id
        self._roots = roots
        self._settings = settings
        self._state_dir = state_dir
        self._indexer: tuple[ProjectResources, ProjectIndexer] | None = None
        self._usage: tuple[ProjectResources, UsageCollector] | None = None

    def root(self) -> Path:
        """The project directory saved in the registry (state lives elsewhere)."""
        return Path(self._roots.find(_Access(self._project), self._project).root_path)

    def indexer(self, resources: ProjectResources) -> ProjectIndexer:
        """The indexer bound to the currently published project resources."""
        if self._indexer is None or self._indexer[0] is not resources:
            indexer = ProjectIndexer(self._project, self.root(), resources.writer)
            self._indexer = (resources, indexer)
        return self._indexer[1]

    def usage(self, resources: ProjectResources) -> UsageCollector:
        """The usage collector of the published resources; the first call resumes old reads."""
        if self._usage is None or self._usage[0] is not resources:
            collector = UsageCollector(resources, self.root(), self._settings)
            self._usage = (resources, collector)
            collector.start()
        return self._usage[1]

    def visible_projects(self) -> tuple[VisibleProject, ...]:
        """The projects of the switcher with their saved databases."""
        return tuple(
            VisibleProject(project, name, root,
                           saved_state_path(self._state_dir, project, Path(root)))
            for project, name, root, _ in list_projects(self._settings.connection))

    async def close(self) -> None:
        if self._usage is not None:
            await self._usage[1].close()
        if self._indexer is not None:
            await self._indexer[1].close()
