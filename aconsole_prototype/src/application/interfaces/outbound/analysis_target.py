"""Analysis root passed into the I18 profile runner.

S01 still owns mounts, environment, and network for this target. I18 only
names the worktree the runner must use.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import final


@final
@dataclass(frozen=True, slots=True)
class AnalysisTarget:
    """Read-only analysis worktree. The value is not an agent or verifier root."""

    worktree: str
