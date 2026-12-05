"""Values exchanged by the H20 open-step command.

``OpenStep`` is the consistent read produced inside the project writer. It
carries the current attempt cursor together with the committed lease and the
node snapshot that I13 needs. ``StepContext`` is the stable answer of one
``step_begin`` call: the same open-step key always maps to the same cursor and
the same packed context.
"""

from __future__ import annotations

from dataclasses import dataclass

from application.context.step_context_shaper import LeaseSnapshot, ShapedContext
from domain.enums.domain_enums import L2StepCursor


@dataclass(frozen=True, slots=True)
class OpenStep:
    """The live attempt, its cursor, and the scoped node snapshot."""

    project_id: str
    plan_id: str
    node_id: str
    node_key: str
    attempt_id: str
    attempt_no: int
    max_attempts: int
    cursor: L2StepCursor | None
    next_seq: int
    revision: int
    lease: LeaseSnapshot
    scope: tuple[str, ...]
    title: str
    description: str
    invariants: str
    contract_sha256: str

    @property
    def step(self) -> L2StepCursor | None:
        """Alias used by callers that name the cursor ``step``."""
        return self.cursor

    @property
    def seq(self) -> int:
        """The sequence number the next committed block will receive."""
        return self.next_seq


@dataclass(frozen=True, slots=True)
class StepContext:
    """The current L2 cursor and its I13 package under one open-step key."""

    node_id: str
    attempt_id: str
    lease_id: str
    fence: int
    revision: int
    cursor: L2StepCursor | None
    next_seq: int
    open_step_key: str
    context: ShapedContext

    @property
    def step(self) -> L2StepCursor | None:
        """Alias used by callers that name the cursor ``step``."""
        return self.cursor

    @property
    def seq(self) -> int:
        """The sequence number the next submitted block will receive."""
        return self.next_seq

    @property
    def digest(self) -> str:
        """Alias for the deterministic open-step key."""
        return self.open_step_key

    @property
    def open(self) -> bool:
        """True while an L2 step still has to be submitted."""
        return self.cursor is not None


__all__ = ["OpenStep", "StepContext"]
