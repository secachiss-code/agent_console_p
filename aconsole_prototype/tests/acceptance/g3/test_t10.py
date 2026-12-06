"""T10: apply scoped Allow and Deny, and keep a miss pending.

The same requested action is answered by an effective Deny in s1, an Allow in
s2, and Pending in s3. The scope is normalized with the shared component
parser, so ``src/application`` does not match a rule for ``src/app``. Deny wins
among equally specific rules. The final path deletes through the same
session-scoped repository W22 uses and checks that a foreign session and a
repeated deletion change nothing.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from application.use_cases.apply_session_approval_rule import (
    ApplySessionApprovalRule,
    ApprovalRule,
    RuleVerdict,
    Scope,
    find_rule,
    match_rule,
)
from domain.enums.domain_enums import ApprovalDecision
from infrastructure.persistence.approval_rule_repository import ApprovalRuleRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer

_S1 = "ses_t10_s1"
_S2 = "ses_t10_s2"
_S3 = "ses_t10_s3"
_TOOL = "shell"
_RISK = "destructive"
_SCOPE = "src/app"
_NEIGHBOUR = "src/application"
_CHANGED = "src/other"
_CHILD = "src/app/build/output.log"
_OTHER_RISK = "network"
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


@dataclass(slots=True)
class _ScopedRepository:
    """Bind the D21-style connection to the T10 repository protocol."""

    connection: sqlite3.Connection
    repository: ApprovalRuleRepository

    def list_rules(self, session_id: str) -> tuple[ApprovalRule, ...]:
        return self.repository.list_rules(self.connection, session_id)

    def remove_rule(self, session_id: str, rule_id: str) -> bool:
        return self.repository.remove_rule(self.connection, session_id, rule_id)


def test_same_scope_yields_deny_allow_and_pending_per_session() -> None:
    rules = (
        _rule("rl_s1_allow", _S1, ApprovalDecision.ALLOW, created=1),
        _rule("rl_s1_deny", _S1, ApprovalDecision.DENY, created=2),
        _rule("rl_s2_allow", _S2, ApprovalDecision.ALLOW, created=1),
    )
    scope = Scope(tool_name=_TOOL, path=_SCOPE)

    denied = match_rule(_S1, _RISK, scope, rules)
    allowed = match_rule(_S2, _RISK, scope, rules)
    missing = match_rule(_S3, _RISK, scope, rules)

    assert denied is RuleVerdict.DENY
    assert denied.decision is ApprovalDecision.DENY
    assert allowed is RuleVerdict.ALLOW
    assert allowed.decision is ApprovalDecision.ALLOW
    assert missing is RuleVerdict.PENDING
    assert missing.decision is None
    matched = find_rule(_S1, _RISK, scope, rules)
    assert matched is not None
    assert matched.rule_id == "rl_s1_deny"


def test_normalized_scope_boundary_and_repeated_request() -> None:
    rules = (
        _rule("rl_s1_allow", _S1, ApprovalDecision.ALLOW, created=1),
        _rule("rl_s1_deny", _S1, ApprovalDecision.DENY, created=2),
        _rule("rl_s2_allow", _S2, ApprovalDecision.ALLOW, created=1),
    )

    assert match_rule(_S1, _RISK, Scope(_SCOPE), rules) is RuleVerdict.DENY
    assert match_rule(_S1, _RISK, Scope(tool_name=_TOOL, path=f"./{_SCOPE}/./"), rules) is (
        RuleVerdict.DENY
    )
    assert match_rule(_S1, _RISK, Scope(tool_name=_TOOL, path=_CHILD), rules) is (RuleVerdict.DENY)
    assert match_rule(_S1, _RISK, Scope(_NEIGHBOUR), rules) is RuleVerdict.PENDING
    assert match_rule(_S2, _RISK, Scope(_NEIGHBOUR), rules) is RuleVerdict.PENDING
    assert match_rule(_S1, _RISK, Scope(_CHANGED), rules) is RuleVerdict.PENDING
    assert match_rule(_S1, _OTHER_RISK, Scope(_SCOPE), rules) is RuleVerdict.PENDING
    assert match_rule(_S1, _RISK, Scope(tool_name="editor", path=_SCOPE), rules) is (
        RuleVerdict.PENDING
    )


def test_repository_deletion_is_session_scoped_and_stops_the_rule(tmp_path: Path) -> None:
    path = _database(tmp_path)
    repository = ApprovalRuleRepository()
    connection = open_project_writer(path)
    try:
        _seed(connection)
        scoped = _ScopedRepository(connection, repository)
        use_case = ApplySessionApprovalRule(scoped)
        scope = Scope(tool_name=_TOOL, path=_SCOPE)

        assert use_case.find(_S1, _RISK, scope) is RuleVerdict.DENY
        assert use_case.find(_S2, _RISK, scope) is RuleVerdict.ALLOW
        assert use_case.find(_S3, _RISK, scope) is RuleVerdict.PENDING

        assert use_case.remove(_S2, "rl_s1_deny") is False
        assert use_case.find(_S1, _RISK, scope) is RuleVerdict.DENY
        assert use_case.remove(_S1, "rl_s1_deny") is True
        assert use_case.remove(_S1, "rl_s1_deny") is False
        assert use_case.find(_S1, _RISK, scope) is RuleVerdict.ALLOW
        assert use_case.find(_S2, _RISK, scope) is RuleVerdict.ALLOW

        assert use_case.remove(_S1, "rl_s1_allow") is True
        assert use_case.find(_S1, _RISK, scope) is RuleVerdict.PENDING
        assert use_case.find(_S2, _RISK, scope) is RuleVerdict.ALLOW
        assert len(repository.list_rules(connection, _S1)) == 0
        assert len(repository.list_rules(connection, _S2)) == 1
    finally:
        connection.close()


def _rule(
    rule_id: str,
    session_id: str,
    behavior: ApprovalDecision,
    *,
    created: int,
) -> ApprovalRule:
    return ApprovalRule(
        rule_id=rule_id,
        session_id=session_id,
        tab_id="tab_t10",
        tool_name=_TOOL,
        command_prefix=_SCOPE,
        scope=_SCOPE,
        risk_tag=_RISK,
        behavior=behavior,
        created_at_epoch_ms=_BASE_MS + created,
    )


def _database(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    path = root / "state.db"
    upgrade(path)
    return path


def _seed(connection: sqlite3.Connection) -> None:
    for session_id in (_S1, _S2, _S3):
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
