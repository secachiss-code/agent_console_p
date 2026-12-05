"""SQL used by the D17 WorkSession repository and the H13/H14 session transitions.

Every session statement binds the session id and project id. The upsert updates
an existing row only when the stored project id matches the aggregate, so one
project cannot read or overwrite another project's session. The H13 archive
UPDATE additionally requires the stored status to still be ``active``. The H14
restore reverses that transition only while the stored workspace is present.
"""

from __future__ import annotations

SELECT_SESSION = " ".join(
    (
        "SELECT session_id, project_id, title, worktree_path, status,",
        "writer_tab_id, workspace_removed, is_isolated_worker, base_ref_oid",
        "FROM work_sessions WHERE session_id = ? AND project_id = ?",
    )
)

SAVE_SESSION = " ".join(
    (
        "INSERT INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?, ?)",
        "ON CONFLICT(session_id) DO UPDATE SET",
        "title = excluded.title,",
        "worktree_path = excluded.worktree_path,",
        "status = excluded.status,",
        "writer_tab_id = excluded.writer_tab_id,",
        "workspace_removed = excluded.workspace_removed,",
        "is_isolated_worker = excluded.is_isolated_worker,",
        "base_ref_oid = excluded.base_ref_oid,",
        "updated_at_epoch_ms = excluded.updated_at_epoch_ms",
        "WHERE work_sessions.project_id = excluded.project_id",
    )
)

UPDATE_WRITER_IF_OWNER = " ".join(
    (
        "UPDATE work_sessions",
        "SET writer_tab_id = ?, updated_at_epoch_ms = ?",
        "WHERE session_id = ? AND project_id = ? AND status = 'active'",
        "AND writer_tab_id IS ?",
    )
)

UPDATE_SESSION_ARCHIVE = " ".join(
    (
        "UPDATE work_sessions",
        "SET status = 'archived', writer_tab_id = NULL,",
        "workspace_removed = ?, updated_at_epoch_ms = ?",
        "WHERE session_id = ? AND project_id = ? AND status = 'active'",
    )
)

UPDATE_SESSION_RESTORE = " ".join(
    (
        "UPDATE work_sessions",
        "SET status = 'active', updated_at_epoch_ms = ?",
        "WHERE session_id = ? AND project_id = ?",
        "AND status = 'archived' AND workspace_removed = 0",
    )
)

INSERT_HANDOVER = " ".join(
    (
        "INSERT INTO handovers (handover_id, session_id, from_agent_id, goal,",
        "done_summary, decisions_json, open_questions_json, next_steps_json,",
        "diff_stat, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, '[]', '[]', '[]', '', ?)",
    )
)

SESSION_COLUMNS = (
    "session_id",
    "project_id",
    "title",
    "worktree_path",
    "status",
    "writer_tab_id",
    "workspace_removed",
    "is_isolated_worker",
    "base_ref_oid",
)

__all__ = [
    "INSERT_HANDOVER",
    "SAVE_SESSION",
    "SELECT_SESSION",
    "SESSION_COLUMNS",
    "UPDATE_WRITER_IF_OWNER",
    "UPDATE_SESSION_ARCHIVE",
    "UPDATE_SESSION_RESTORE",
]
