from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import ClassVar

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.state_block import StateBlock
from domain.enums.domain_enums import AttemptStatus, L2StepCursor
from domain.policies.scope_policy import ScopePolicy


def _no_blocks() -> list[StateBlock]:
    return []


@dataclass(slots=True)
class NodeAttempt:
    attempt_id: str
    node_id: str
    attempt_no: int
    base_oid: str
    contract_sha256: str
    status: AttemptStatus = AttemptStatus.RUNNING
    blocks: list[StateBlock] = field(default_factory=_no_blocks)

    MAX_ATTEMPTS: ClassVar[int] = 4

    def __post_init__(self) -> None:
        if not 1 <= self.attempt_no <= self.MAX_ATTEMPTS:
            raise AconsoleError(
                code=ErrorCode.ATTEMPTS_EXHAUSTED,
                category=ErrorCategory.DOMAIN,
                message=(
                    f"Attempt number {self.attempt_no} out of allowed bounds "
                    f"[1..{self.MAX_ATTEMPTS}]"
                ),
            )

    def get_cursor(self) -> L2StepCursor | None:
        """Attempt 1 walks spec, patch, test, verify. Later attempts skip spec."""
        if self.status != AttemptStatus.RUNNING:
            return None
        done_steps = {block.step for block in self.blocks}
        if self.attempt_no == 1 and L2StepCursor.SPEC not in done_steps:
            return L2StepCursor.SPEC
        for step in (L2StepCursor.PATCH, L2StepCursor.TEST, L2StepCursor.VERIFY):
            if step not in done_steps:
                return step
        return None

    def record_step(
        self,
        step: L2StepCursor,
        delta_sha256: str,
        receipt_hash: str | None = None,
    ) -> StateBlock:
        expected = self.get_cursor()
        if expected != step:
            expected_label = expected.value if expected is not None else "none"
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"L2 step out of order: expected '{expected_label}', got '{step.value}'",
                hint="Follow strict L2 cursor: spec -> patch -> test -> verify",
            )
        prev_hash = self.blocks[-1].block_hash() if self.blocks else self.base_oid
        block = StateBlock(
            seq=len(self.blocks) + 1,
            step=step,
            prev_block_hash=prev_hash,
            contract_sha256=self.contract_sha256,
            delta_sha256=delta_sha256,
            receipt_hash=receipt_hash,
        )
        self.blocks.append(block)
        return block

    @staticmethod
    def compute_state_hash(
        changed_file_hashes: Mapping[str, str],
        artifact_paths: Sequence[str],
    ) -> str:
        """TD-HDG-RECEIPT-1: artifact paths never enter the gate receipt hash."""
        filtered = {
            path: digest
            for path, digest in changed_file_hashes.items()
            if not artifact_paths or not ScopePolicy.paths_overlap((path,), artifact_paths)
        }
        canonical = json.dumps(sorted(filtered.items()), separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def mark_passed(self) -> None:
        if self.get_cursor() is not None:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message="Cannot pass attempt before verify step",
            )
        self.status = AttemptStatus.PASSED

    def mark_failed(self) -> None:
        self.status = AttemptStatus.FAILED

    def mark_abandoned(self) -> None:
        self.status = AttemptStatus.ABANDONED
