"""Long-lived services of one selected workspace: project root, code index, token usage."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import final

from bootstrap.browser_errors import busy
from bootstrap.context_economy import ContextEconomy
from bootstrap.extension_services import ExtensionServices
from bootstrap.finding_fixes import FindingFixes
from bootstrap.fix_agent_dto import Agent
from bootstrap.fix_launch import FixLaunches
from bootstrap.fix_usage import FixUsage
from bootstrap.project_analysis import ProjectAnalysis
from bootstrap.settings_lease import SettingsLease
from bootstrap.usage_collector import UsageCollector
from infrastructure.agents.approval_hook_launch import agent_kind
from infrastructure.index.project_indexer import ProjectIndexer
from infrastructure.persistence.browser_setup_store import list_projects
from infrastructure.persistence.fix_settings_store import model_parallel
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.project_state_location import saved_state_path
from infrastructure.persistence.terminal_profile_store import profile_executable
from infrastructure.persistence.visible_projects_dto import VisibleProject
from infrastructure.pty.local_pty_launch import local_path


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
        fix_notify: Callable[[], object] | None = None,
    ) -> None:
        self._project = project_id
        self._roots = roots
        self._settings = settings
        self._state_dir = state_dir
        self._extensions = extensions
        self._notify = notify
        self._fix_notify = fix_notify or notify
        self._analysis: tuple[ProjectResources, ProjectAnalysis] | None = None
        self._usage: tuple[ProjectResources, UsageCollector] | None = None
        self._fixes: tuple[ProjectAnalysis, FindingFixes] | None = None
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

    def fixes(self, resources: ProjectResources) -> FindingFixes:
        """The fix queue of the project; its history lives beside the installed extensions."""
        analysis = self.analysis(resources)
        if self._fixes is None or self._fixes[0] is not analysis:
            folder = self._extensions.folder.parent / "projects" / self._project / "fixes"

            def economy(session: str) -> ContextEconomy:
                return ContextEconomy(self._project, session, self._settings, resources.writer,
                                      resources.cache, resources.reads)

            self._fixes = analysis, FindingFixes(
                self.root(), analysis, self._extensions, folder, self._fix_notify, self._agent,
                FixLaunches(economy), lambda: FixUsage(self.usage(resources), resources),
                lambda: model_parallel(self._settings.connection), self._project)
        return self._fixes[1]

    def _agent(self, profile: str) -> Agent | None:
        found = profile_executable(self._settings.connection, profile) if profile else None
        if found is None:
            return None
        executable = local_path(found)
        kind = agent_kind(executable, profile)
        return Agent(kind, executable) if kind is not None else None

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
            or (self._usage is not None and self._usage[1].recovering) \
            or (self._fixes is not None and self._fixes[1].busy)

    def pause(self, paused: bool) -> None:
        if self._analysis is not None:
            self._analysis[1].indexer.pause(paused)

    def _require_open(self) -> None:
        if self._closed:
            raise busy("This project is closing.", "closing")

    async def close(self) -> None:
        self._closed = True
        # A running fix ends first: its last usage is read before the collector stops.
        if self._fixes is not None:
            await self._fixes[1].close()
        if self._usage is not None:
            await self._usage[1].close()
        if self._analysis is not None:
            await self._analysis[1].close()
