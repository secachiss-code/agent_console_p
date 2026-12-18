"""The CLI that makes the fixes chosen with one profile."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Agent:
    kind: str
    """``claude``, ``codex`` or ``opencode``."""
    executable: Path
