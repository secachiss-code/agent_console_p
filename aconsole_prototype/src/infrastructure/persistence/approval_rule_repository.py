"""Read and delete session approval rules through the project writer.

The T10 matcher is pure; this adapter is the shared persistence path used by
T10 and W22. Selection and deletion both include ``session_id``, so a rule of
one confirmed session cannot be listed or removed through another session.
Deletion returns ``False`` for a missing or repeated id and never widens to a
tool or prefix match.
"""

from __future__ import annotations

import sqlite3
from typing import TypeGuard, final

from application.use_cases.apply_session_approval_rule_dto import ApprovalRule
from domain.enums.domain_enums import ApprovalDecision
from infrastructure.persistence.approval_rule_sql import LIST_RULES, REMOVE_RULE
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread


def list_rules(conn: sqlite3.Connection, session_id: str) -> tuple[ApprovalRule, ...]:
    """Return the session's rules in stable creation order."""
    _ = _required(session_id, "session_id")
    cursor = conn.execute(LIST_RULES, (session_id,))
    try:
        raw: object = cursor.fetchall()
    finally:
        cursor.close()
    if not _is_rows(raw):
        raise ValueError("session_approval_rules query returned invalid rows")
    return tuple(_rule(row) for row in raw)


def remove_rule(conn: sqlite3.Connection, session_id: str, rule_id: str) -> bool:
    """Delete one rule inside one session and report whether a row changed."""
    _ = _required(session_id, "session_id")
    _ = _required(rule_id, "rule_id")
    cursor = conn.execute(REMOVE_RULE, (session_id, rule_id))
    try:
        changed = cursor.rowcount
    finally:
        cursor.close()
    return changed > 0


@final
class ApprovalRuleRepository:
    """A persistence facade for T10 matching and W22 deletion."""

    def list_rules(self, conn: sqlite3.Connection, session_id: str) -> tuple[ApprovalRule, ...]:
        return list_rules(conn, session_id)

    def remove_rule(self, conn: sqlite3.Connection, session_id: str, rule_id: str) -> bool:
        return remove_rule(conn, session_id, rule_id)

    def delete_rule(self, conn: sqlite3.Connection, session_id: str, rule_id: str) -> bool:
        return remove_rule(conn, session_id, rule_id)

    async def list_rules_async(
        self,
        writer: SqliteWriterThread,
        session_id: str,
    ) -> tuple[ApprovalRule, ...]:
        def operation(connection: sqlite3.Connection) -> tuple[ApprovalRule, ...]:
            return list_rules(connection, session_id)

        return await writer.submit(operation)

    async def remove_rule_async(
        self,
        writer: SqliteWriterThread,
        session_id: str,
        rule_id: str,
    ) -> bool:
        def operation(connection: sqlite3.Connection) -> bool:
            return remove_rule(connection, session_id, rule_id)

        return await writer.submit(operation)

    async def delete_rule_async(
        self,
        writer: SqliteWriterThread,
        session_id: str,
        rule_id: str,
    ) -> bool:
        return await self.remove_rule_async(writer, session_id, rule_id)


def _rule(row: tuple[object, ...]) -> ApprovalRule:
    if len(row) != 7:
        raise ValueError("session_approval_rules row has an unexpected shape")
    rule_id = _row_text(row[0], "rule_id")
    session_id = _row_text(row[1], "session_id")
    tab_id = _row_text(row[2], "tab_id")
    tool_name = _row_text(row[3], "tool_name")
    command_prefix = _row_text(row[4], "command_prefix")
    decision = _row_behavior(row[5])
    created = _row_ms(row[6])
    return ApprovalRule(
        rule_id=rule_id,
        session_id=session_id,
        tab_id=tab_id,
        tool_name=tool_name,
        command_prefix=command_prefix,
        scope=command_prefix,
        behavior=decision,
        created_at_epoch_ms=created,
    )


def _row_text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"session_approval_rules {field} is invalid")
    return value


def _row_behavior(value: object) -> ApprovalDecision:
    if not isinstance(value, str):
        raise ValueError("session_approval_rules behavior is invalid")
    try:
        decision = ApprovalDecision(value)
    except ValueError:
        raise ValueError("session_approval_rules behavior is invalid") from None
    if decision not in (ApprovalDecision.ALLOW, ApprovalDecision.DENY):
        raise ValueError("session_approval_rules behavior is invalid")
    return decision


def _row_ms(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise ValueError("session_approval_rules created_at_epoch_ms is invalid")
    return value


def _is_rows(value: object) -> TypeGuard[list[tuple[object, ...]]]:
    if not isinstance(value, list):
        return False
    return all(
        _is_row(item)  # pyright: ignore[reportUnknownArgumentType]
        for item in value  # pyright: ignore[reportUnknownVariableType]
    )


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _required(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError(f"{field} must be a non-empty string")
    return value


__all__ = ["ApprovalRuleRepository", "list_rules", "remove_rule"]
