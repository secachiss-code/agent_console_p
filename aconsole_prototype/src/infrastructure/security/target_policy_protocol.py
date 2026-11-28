"""Read-only view of an S01 execution policy and a live environment.

S01 owns the three targets. This module only names the attributes the
inspector is allowed to read: mounts, env, and network. Mount fields are
source, destination, and access (``ro`` or ``rw``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol


class MountView(Protocol):
    @property
    def source(self) -> str: ...

    @property
    def destination(self) -> str: ...

    @property
    def access(self) -> str: ...


class TargetPolicy(Protocol):
    def allowed_mounts(self, target_kind: str, worktree: str) -> Sequence[MountView]: ...

    def allowed_env(self, target_kind: str) -> Mapping[str, str]: ...

    def allowed_network(self, target_kind: str) -> bool: ...


class ObservedEnvironment(Protocol):
    @property
    def mounts(self) -> Sequence[MountView] | None: ...

    @property
    def env(self) -> Mapping[str, str] | None: ...

    @property
    def network(self) -> bool | None: ...
