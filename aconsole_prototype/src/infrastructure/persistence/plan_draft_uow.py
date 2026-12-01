"""SQLite unit of work for the H24 draft graph save.

``SqliteWriterThread`` serializes the replay lookup, the draft revision
comparison, the topology/node/edge write, and the receipt insert. A failure on
any row rolls the whole callback back, including the replay reservation, so a
retry after the fault applies exactly one graph.
"""

from __future__ import annotations

from typing import final

from application.use_cases.draft_graph_dto import (
    DraftEdge,
    DraftNode,
    DraftReceipt,
)
from infrastructure.persistence.plan_draft_ops import save_draft_if_current
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


@final
class SqlitePlanDraftUnitOfWork:
    """A project-scoped draft save adapter over the published writer."""

    def __init__(self, project_id: str, writer: SqliteWriterThread) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        self._project_id: str = project_id
        self._writer: SqliteWriterThread = writer

    @property
    def project_id(self) -> str:
        return self._project_id

    async def save_draft_if_current(
        self,
        plan_id: str,
        expected_revision: int,
        nodes: tuple[DraftNode, ...],
        edges: tuple[DraftEdge, ...],
        *,
        request_id: str,
        request_digest: str,
        actor_id: str,
    ) -> DraftReceipt:
        """Replay or commit one graph only while the draft revision matches."""
        return await self._writer.submit(
            lambda connection: save_draft_if_current(
                connection,
                self._project_id,
                plan_id,
                expected_revision,
                nodes,
                edges,
                request_id=request_id,
                request_digest=request_digest,
                actor_id=actor_id,
            ),
        )


__all__ = ["SqlitePlanDraftUnitOfWork"]
