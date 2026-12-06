"""SQL used by the T10 session approval rule repository."""

from __future__ import annotations

LIST_RULES = " ".join(
    (
        "SELECT rule_id, session_id, tab_id, tool_name, command_prefix,",
        "behavior, created_at_epoch_ms",
        "FROM session_approval_rules WHERE session_id = ?",
        "ORDER BY created_at_epoch_ms, rule_id",
    )
)

REMOVE_RULE = " ".join(
    (
        "DELETE FROM session_approval_rules",
        "WHERE session_id = ? AND rule_id = ?",
    )
)

__all__ = ["LIST_RULES", "REMOVE_RULE"]
