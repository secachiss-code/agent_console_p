"""Create sessions so that a lost connection never separates a commit from its event."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import final

from application.use_cases.create_session import CreateSession
from application.use_cases.read_app_snapshot import Principal, ProjectStream
from bootstrap.project_lifecycle import ProjectLifecycle
from contracts import command_dto as dto
from contracts.snapshot_dto import SessionSnapshot
from infrastructure.persistence.agent_profile_store import AgentProfileStore
from infrastructure.persistence.project_registry_store import ProjectRegistryStore
from infrastructure.persistence.session_create_uow import SqliteSessionCreateUnitOfWork
from infrastructure.persistence.worktree_preparer import DirectoryWorktreePreparer


@dataclass(frozen=True, slots=True)
class _ProjectAccess:
    project_id: str
    actor_id: str

    @property
    def project_ids(self) -> frozenset[str]:
        return frozenset({self.project_id})


@final
class SessionCreation:
    def __init__(
        self, project_id: str, projects: ProjectLifecycle, stream: ProjectStream,
        roots: ProjectRegistryStore, profiles: AgentProfileStore,
        announce: Callable[[SessionSnapshot], None],
    ) -> None:
        self._project = project_id
        self._projects = projects
        self._stream = stream
        self._roots = roots
        self._profiles = profiles
        self._announce = announce
        self._create: CreateSession | None = None
        self._tasks: set[asyncio.Task[SessionSnapshot]] = set()
        self._announced: set[str] = set()

    @property
    def busy(self) -> bool:
        return bool(self._tasks)

    async def finish(self) -> None:
        if self._tasks:
            _ = await asyncio.wait(tuple(self._tasks))

    async def create(self, principal: Principal, raw: dto.CreateSessionParams) -> SessionSnapshot:
        task = asyncio.create_task(self._create_and_announce(principal, raw))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(task)

    async def _create_and_announce(
        self, principal: Principal, raw: dto.CreateSessionParams,
    ) -> SessionSnapshot:
        """A repeat announces a session whose event did not go out the first time."""
        async with self._stream.sequencer:
            resources = await self._projects.activate(self._project, principal)
            if self._create is None:
                uow = SqliteSessionCreateUnitOfWork(
                    self._project, resources.writer, DirectoryWorktreePreparer())
                self._create = CreateSession(uow, self._roots, self._profiles)
            session = await self._create.execute(
                _ProjectAccess(principal.project_id, principal.actor_id),
                raw.request_id, raw.title, raw.profile_id,
            )
            if session.session_id not in self._announced:
                self._announce(session)
                self._announced.add(session.session_id)
        return session
