"""Long-lived services of one selected workspace: project root, code index, token usage."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import final

from bootstrap.browser_errors import busy
from bootstrap.extension_services import ExtensionServices
from bootstrap.project_analysis import ProjectAnalysis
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
        state_dir: Path | None, extensions: ExtensionServices, notify: Callable[[], object],
    ) -> None:
        self._project = project_id
        self._roots = roots
        self._settings = settings
        self._state_dir = state_dir
        self._extensions = extensions
        self._notify = notify
        self._analysis: tuple[ProjectResources, ProjectAnalysis] | None = None
        self._usage: tuple[ProjectResources, UsageCollector] | None = None
        self._closed = False

    def root(self) -> Path:
        """The project directory saved in the registry (state lives elsewhere)."""
        return Path(self._roots.find(_Access(self._project), self._project).root_path)

    def analysis(self, resources: ProjectResources) -> ProjectAnalysis:
        """Index and checks bound to the currently published project resources."""
        self._require_open()
        if self._analysis is None or self._analysis[0] is not resources:
            analysis = ProjectAnalysis(self.root(), resources, self._extensions, self._notify)
            self._analysis = (resources, analysis)
        return self._analysis[1]

    def indexer(self, resources: ProjectResources) -> ProjectIndexer:
        return self.analysis(resources).indexer

    def usage(self, resources: ProjectResources) -> UsageCollector:
        """The usage collector of the published resources; the first call resumes old reads."""
        self._require_open()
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

    def busy(self) -> bool:
        return (self._analysis is not None and self._analysis[1].busy) \
            or (self._usage is not None and self._usage[1].recovering)

    def pause(self, paused: bool) -> None:
        if self._analysis is not None:
            self._analysis[1].indexer.pause(paused)

    def _require_open(self) -> None:
        if self._closed:
            raise busy("This project is closing.", "closing")

    async def close(self) -> None:
        self._closed = True
        if self._usage is not None:
            await self._usage[1].close()
        if self._analysis is not None:
            await self._analysis[1].close()
