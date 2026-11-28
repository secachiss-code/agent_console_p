from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FreezeContractItem:
    node_key: str
    level: int
    paths: tuple[str, ...]
    parent_paths: tuple[str, ...] | None = None
    invariants: str | None = None
    gate_profile: Mapping[str, Sequence[str]] | None = None
    artifact_paths: tuple[str, ...] = ()
