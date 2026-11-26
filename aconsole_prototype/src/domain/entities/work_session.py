from __future__ import annotations

from dataclasses import dataclass

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import SessionStatus


@dataclass(slots=True)
class WorkSession:
    """Single writer of a worktree, plus isolated-worker handoff."""

    session_id: str
    project_id: str
    title: str
    worktree_path: str
    status: SessionStatus = SessionStatus.ACTIVE
    writer_tab_id: str | None = None
    workspace_removed: bool = False
    is_isolated_worker: bool = False
    base_ref_oid: str | None = None

    def acquire_writer(self, tab_id: str) -> None:
        """Take the exclusive write lock, or raise WORKTREE_BUSY."""
        if self.status != SessionStatus.ACTIVE:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot attach tab '{tab_id}': session is {self.status.value}",
            )
        if self.writer_tab_id is not None and self.writer_tab_id != tab_id:
            raise AconsoleError(
                code=ErrorCode.WORKTREE_BUSY,
                category=ErrorCategory.DOMAIN,
                message=f"Worktree '{self.worktree_path}' is owned by tab '{self.writer_tab_id}'",
                hint="Execute session.handoff or spawn an isolated worker",
                details={"owner_tab_id": self.writer_tab_id},
            )
        self.writer_tab_id = tab_id

    def handoff_writer(self, new_tab_id: str) -> str | None:
        """Pass the directory after the previous process has stopped."""
        if self.status != SessionStatus.ACTIVE:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message="Cannot handoff an archived session",
            )
        previous = self.writer_tab_id
        self.writer_tab_id = new_tab_id
        return previous

    def release_writer(self, tab_id: str) -> None:
        if self.writer_tab_id == tab_id:
            self.writer_tab_id = None

    def archive(self, workspace_removed: bool = False) -> None:
        self.writer_tab_id = None
        self.status = SessionStatus.ARCHIVED
        self.workspace_removed = workspace_removed

    def restore(self) -> None:
        if self.status != SessionStatus.ARCHIVED:
            return
        if self.workspace_removed:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"Cannot restore session '{self.session_id}': worktree was deleted",
            )
        self.status = SessionStatus.ACTIVE

    @staticmethod
    def assert_integration_fresh(
        preview_source_oid: str,
        preview_target_oid: str,
        actual_source_oid: str,
        actual_target_oid: str,
    ) -> None:
        """Two-phase OID check before an isolated worker is integrated."""
        if preview_source_oid != actual_source_oid or preview_target_oid != actual_target_oid:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.DOMAIN,
                message="Worktree OIDs changed between integratePreview and integrate",
                hint="Re-run session.integratePreview to inspect updated diff",
            )
