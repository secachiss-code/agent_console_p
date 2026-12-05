"""Default I13 input source for the H20 open-step command.

The persistent snapshot already carries the node scope, title, description,
invariants, and the frozen contract digest. A deployment that owns the project
root can pass the read target source and handoff text explicitly, while the
default keeps the command usable before the file reader is wired.
"""

from __future__ import annotations

from typing import final

from application.context.step_context_shaper import StepContextInputs
from application.use_cases.begin_node_step_dto import OpenStep


@final
class SnapshotContextSource:
    """Turn the verified open-step snapshot into valid I13 inputs."""

    def __init__(
        self,
        *,
        target_source: str | None = None,
        handoff: str | None = None,
        direction: str | None = None,
        contract: str | None = None,
    ) -> None:
        self._target_source: str | None = target_source
        self._handoff: str | None = handoff
        self._direction: str | None = direction
        self._contract: str | None = contract

    async def inputs_for(self, step: OpenStep) -> StepContextInputs:
        """Return one deterministic package of scoped step inputs."""
        target_path = step.scope[0] if step.scope else ""
        cursor = "none" if step.cursor is None else step.cursor.value
        return StepContextInputs(
            project_id=step.project_id,
            node_id=step.node_id,
            attempt_id=step.attempt_id,
            fence=step.lease.fence,
            revision=step.revision,
            scope=step.scope,
            target_path=target_path,
            target_source=step.description if self._target_source is None else self._target_source,
            lease=step.lease,
            handoff=self._handoff_text(step, cursor),
            direction=step.invariants if self._direction is None else self._direction,
            contract=step.contract_sha256 if self._contract is None else self._contract,
        )

    def _handoff_text(self, step: OpenStep, cursor: str) -> str:
        if self._handoff is not None:
            return self._handoff
        return (
            f"attempt {step.attempt_no}/{step.max_attempts}; "
            f"cursor: {cursor}; next seq: {step.next_seq}"
        )


__all__ = ["SnapshotContextSource"]
