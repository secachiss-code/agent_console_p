"""Capture a project view and its event watermark from one revision.

The project stream owner holds one sequencer, one :class:`EventRing`, and one
epoch. A writer commits state and publishes its event under that sequencer, so
a capture cannot observe the state between commit and publish. ``capture``
runs the read inside the same sequencer, takes the ring's ``latest_seq``
without keeping a second counter, and returns both values as one
``SnapshotEnvelope``.

Events already reflected in the read state have ``seq <= snapshot.seq``; the
ring's catchup returns only later events. A consumer that applies the snapshot
and then catches up from ``snapshot.seq`` therefore observes each mutation
exactly once. A stream whose publish failed changes its epoch instead of
reusing the old watermark, so a stale delta cannot be applied to a new view.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol, final

from contracts.snapshot_dto import (
    AppSnapshot,
    EventDelta,
    NodeSnapshot,
    SessionSnapshot,
    SnapshotEnvelope,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ActorRole


class _EventRing(Protocol):
    """The history owned by a project stream. It is the counter of record."""

    @property
    def latest_seq(self) -> int: ...

    def append(self, event_type: str, body_json: str) -> EventDelta: ...


class _SnapshotReader(Protocol):
    """Read project state as one snapshot. The read pool owns the transaction."""

    async def read_snapshot(
        self,
    ) -> tuple[Iterable[SessionSnapshot], Iterable[NodeSnapshot]]: ...


class _SnapshotSource(Protocol):
    """Resolve the stream and its project-scoped reader by project id."""

    def stream_for(self, project_id: str) -> _Stream: ...

    def reader_for(self, project_id: str) -> _SnapshotReader: ...


@dataclass(frozen=True, slots=True)
class _Principal:
    """The authenticated caller, already narrowed to one active project."""

    project_id: str
    actor_id: str = ""
    actor: ActorRole = ActorRole.HUMAN
    tab_id: str = ""
    epoch: str = ""
    """The generation of the open project that the connection was made for."""


@dataclass(frozen=True, slots=True)
class _Stream:
    """The singleton per project that orders commits, publishes, and reads.

    ``epoch`` is fixed for this instance. Replacing the stream instance (or
    assigning a new epoch under the sequencer) is what tells consumers that a
    delta from the previous generation must not be applied.
    """

    project_id: str
    epoch: str
    ring: _EventRing
    sequencer: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def publish(self, event_type: str, body_json: str) -> EventDelta:
        """Append one event under the shared sequencer."""
        async with self.sequencer:
            return self.ring.append(event_type, body_json)


Principal = _Principal
ProjectStream = _Stream
SnapshotReader = _SnapshotReader
SnapshotSource = _SnapshotSource


async def capture(stream: ProjectStream, reader: SnapshotReader) -> SnapshotEnvelope:
    """Read state and the ring watermark under one shared barrier."""
    async with stream.sequencer:
        sessions, nodes = await reader.read_snapshot()
        session_rows = tuple(sessions)
        _reject_foreign_sessions(session_rows, stream.project_id)
        snapshot = AppSnapshot(
            seq=stream.ring.latest_seq,
            sessions=session_rows,
            nodes=tuple(nodes),
        )
        return SnapshotEnvelope(epoch=stream.epoch, snapshot=snapshot)


@final
class ReadAppSnapshot:
    """Return the ``app.snapshot`` envelope for the principal's project."""

    def __init__(self, source: SnapshotSource) -> None:
        self._source: SnapshotSource = source

    async def execute(self, principal: Principal, project_id: str) -> SnapshotEnvelope:
        """Capture ``project_id`` only when the principal owns that scope."""
        _authorize(principal, project_id)
        stream = self._source.stream_for(project_id)
        if stream.project_id != project_id:
            _reject_scope(project_id, stream.project_id)
        reader = self._source.reader_for(project_id)
        return await capture(stream, reader)


def _authorize(principal: Principal, project_id: str) -> None:
    if principal.project_id != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot read project {project_id}",
            details={"check": "project", "project_id": project_id},
        )


def _reject_scope(requested: str, actual: str) -> None:
    raise AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=ErrorCategory.SECURITY,
        message=f"stream for project {requested} belongs to {actual}",
        details={"check": "stream_project", "project_id": requested},
    )


def _reject_foreign_sessions(
    sessions: tuple[SessionSnapshot, ...],
    project_id: str,
) -> None:
    for session in sessions:
        if session.project_id != project_id:
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message=f"snapshot for project {project_id} contains a foreign session",
                details={"check": "snapshot_project", "project_id": project_id},
            )


__all__ = [
    "Principal",
    "ProjectStream",
    "ReadAppSnapshot",
    "SnapshotReader",
    "SnapshotSource",
    "capture",
]
