"""Live environments for cards that start a process after S02.

``matching_environment`` copies the S01 policy. ``undeclared_home_environment``
adds one mount whose source is an artificial home path supplied by the
caller. Neither builder reads the process user's home directory.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from infrastructure.security.target_policy_protocol import MountView, TargetPolicy

_READ_WRITE = "rw"
_UNDECLARED_DESTINATION = "/mnt/undeclared-home"


@dataclass(frozen=True, slots=True)
class _Mount:
    source: str
    destination: str
    access: str


@dataclass(frozen=True, slots=True)
class _Snapshot:
    mounts: tuple[MountView, ...] | None
    env: Mapping[str, str] | None
    network: bool | None


def matching_environment(
    policy: TargetPolicy,
    *,
    target_kind: str,
    worktree: str,
) -> _Snapshot:
    """Live environment whose mounts, env, and network copy the S01 policy."""
    return _Snapshot(
        tuple(policy.allowed_mounts(target_kind, worktree)),
        dict(policy.allowed_env(target_kind)),
        policy.allowed_network(target_kind),
    )


def undeclared_home_environment(
    policy: TargetPolicy,
    *,
    target_kind: str,
    worktree: str,
    artificial_home: str,
) -> _Snapshot:
    """Policy environment plus one mount of an artificial home directory."""
    base = matching_environment(policy, target_kind=target_kind, worktree=worktree)
    extra = _Mount(artificial_home, _UNDECLARED_DESTINATION, _READ_WRITE)
    mounts = () if base.mounts is None else base.mounts
    return _Snapshot((*mounts, extra), base.env, base.network)


def environment_snapshot(
    mounts: Sequence[MountView] | None,
    env: Mapping[str, str] | None,
    network: bool | None,
) -> _Snapshot:
    """Build a live environment description from already chosen values."""
    stored = None if mounts is None else tuple(mounts)
    copied = None if env is None else dict(env)
    return _Snapshot(stored, copied, network)
