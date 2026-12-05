"""Persist a manual accepted exit after all four attempts were exhausted.

``RecoverNode`` is the application boundary for H06. It checks the
authenticated project, the confirmed HUMAN actor, the exact commit OID, and the
external evidence reference before any writer call. The scoped unit of work
then reloads the node inside the writer transaction, refuses a missing budget or
any status other than ``BLOCKED``/``FAILED``, and applies
:meth:`PlanNode.accept_commit`. The accepted OID, report reference, and every
failed attempt stay stored. The recovery audit is a separate durable operation
row, never a ``gate_receipts`` row, so a manual acceptance cannot forge a green
gate verification. An identical retry returns the first receipt and writes no
second audit row.
"""

from __future__ import annotations

from typing import final

from application.use_cases.recover_node_dto import RecoveryReceipt
from application.use_cases.recover_node_protocol import (
    Principal,
    RecoverNodeUnitOfWork,
)
from application.use_cases.recover_node_validation import (
    authorize_project,
    confirmed_human,
    validated_commit_oid,
    validated_node_id,
    validated_report_ref,
)


@final
class RecoverNode:
    """Validate one manual acceptance, then let the scoped writer commit it."""

    def __init__(self, uow: RecoverNodeUnitOfWork) -> None:
        self._uow: RecoverNodeUnitOfWork = uow

    async def recover(
        self,
        principal: Principal,
        node_id: str,
        commit_oid: str,
        report_ref: str,
    ) -> RecoveryReceipt:
        """Accept ``commit_oid`` for one exhausted node and return its receipt."""
        safe_node = validated_node_id(node_id)
        safe_oid = validated_commit_oid(commit_oid)
        safe_ref = validated_report_ref(report_ref)
        authorize_project(principal, self._uow.project_id)
        actor = confirmed_human(principal)
        return await self._uow.accept_commit(
            safe_node,
            safe_oid,
            safe_ref,
            actor,
        )

    async def execute(
        self,
        principal: Principal,
        node_id: str,
        commit_oid: str,
        report_ref: str,
    ) -> RecoveryReceipt:
        """Compatibility entry point for command bindings that spell it execute."""
        return await self.recover(principal, node_id, commit_oid, report_ref)


async def recover(
    principal: Principal,
    node_id: str,
    commit_oid: str,
    report_ref: str,
    *,
    uow: RecoverNodeUnitOfWork,
) -> RecoveryReceipt:
    """Module-level form of :meth:`RecoverNode.recover`."""
    return await RecoverNode(uow).recover(
        principal,
        node_id,
        commit_oid,
        report_ref,
    )


__all__ = [
    "Principal",
    "RecoverNode",
    "RecoverNodeUnitOfWork",
    "RecoveryReceipt",
    "recover",
]
