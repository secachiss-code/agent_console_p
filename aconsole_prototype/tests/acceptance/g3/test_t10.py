"""T10: a stored approval rule is listed and removed only through its own session."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from domain.enums.domain_enums import ApprovalDecision
from infrastructure.persistence.approval_rule_repository import ApprovalRuleRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer

_S1 = "ses_t10_s1"
_S2 = "ses_t10_s2"
_TOOL = "shell"
_SCOPE = "src/app"
_BASE_MS = 1_700_000_000_000

_ENSURE_SESSION = " ".join(
    (
        "INSERT OR IGNORE INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_INSERT_RULE = " ".join(
    (
        "INSERT INTO session_approval_rules (",
        "rule_id, session_id, tab_id, tool_name, command_prefix, behavior,",
        "created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)


def test_listing_and_deletion_stay_inside_the_session(tmp_path: Path) -> None:
    repository = ApprovalRuleRepository()
    connection = open_project_writer(_database(tmp_path))
    try:
        _seed(connection)
        first = repository.list_rules(connection, _S1)
        assert [(rule.rule_id, rule.behavior) for rule in first] == [
            ("rl_s1_allow", ApprovalDecision.ALLOW),
            ("rl_s1_deny", ApprovalDecision.DENY),
        ]
        assert first[0].scope == _SCOPE

        assert repository.remove_rule(connection, _S2, "rl_s1_deny") is False
        assert len(repository.list_rules(connection, _S1)) == 2
        assert repository.remove_rule(connection, _S1, "rl_s1_deny") is True
        assert repository.remove_rule(connection, _S1, "rl_s1_deny") is False

        assert [r.rule_id for r in repository.list_rules(connection, _S1)] == ["rl_s1_allow"]
        assert [r.rule_id for r in repository.list_rules(connection, _S2)] == ["rl_s2_allow"]
    finally:
        connection.close()


def _database(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _seed(connection: sqlite3.Connection) -> None:
    for session_id in (_S1, _S2):
        _ = connection.execute(
            _ENSURE_SESSION,
            (
                session_id,
                "prj_t10",
                "T10 approval rules",
                f"/worktrees/{session_id}",
                "active",
                None,
                0,
                0,
                None,
                None,
                _BASE_MS,
                _BASE_MS,
            ),
        ).close()
    for rule_id, session_id, behavior, created in (
        ("rl_s1_allow", _S1, "allow", 1),
        ("rl_s1_deny", _S1, "deny", 2),
        ("rl_s2_allow", _S2, "allow", 1),
    ):
        _ = connection.execute(
            _INSERT_RULE,
            (
                rule_id,
                session_id,
                "tab_t10",
                _TOOL,
                _SCOPE,
                behavior,
                _BASE_MS + created,
            ),
        ).close()
