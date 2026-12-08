"""Compare a live environment with the S01 target policy before start.

A mount is admitted only when its source, destination, and access are
all inside the policy. A read-only permit does not allow a writable
mount of the same path. An extra mount, a wider access mode, or a value
that cannot be read raises ISOLATION_VIOLATION. ``start`` invokes the
launch callable only after ``inspect``. Paths are lexical. The user
home directory is not read.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.security.effective_environment_dto import (
    EffectiveEnvironment,
    EffectiveExpectation,
    MountFact,
)
from infrastructure.security.target_policy_protocol import (
    MountView,
    ObservedEnvironment,
    TargetPolicy,
)

_RO = "ro"
_RW = "rw"


@dataclass(frozen=True, slots=True)
class _Mount:
    source: str
    destination: str
    access: str


class FailClosedInspector:
    """Admit a process only when the live environment is inside the policy."""

    def inspect(
        self,
        policy: TargetPolicy,
        actual: ObservedEnvironment,
        *,
        target_kind: str,
        worktree: str,
    ) -> None:
        """Raise when the live environment exceeds the S01 policy."""
        permitted = _load_mounts(policy.allowed_mounts(target_kind, worktree))
        permitted_env = _load_env(policy.allowed_env(target_kind))
        permitted_network = policy.allowed_network(target_kind)
        if permitted is None or permitted_env is None:
            _fail("Target policy could not be read")
        mounts = actual.mounts
        env = actual.env
        network = actual.network
        if mounts is None or env is None or network is None:
            _fail("Live environment could not be read")
        observed = _load_mounts(mounts)
        observed_env = _load_env(env)
        if observed is None or observed_env is None:
            _fail("Live environment could not be read")
        wider = _wider_mount(observed, permitted)
        if wider is not None:
            text = f"{wider.source} -> {wider.destination} ({wider.access})"
            _fail(f"Mount {text} is outside the target policy")
        extra_env = _wider_env(observed_env, permitted_env)
        if extra_env is not None:
            _fail(f"Environment variable '{extra_env}' is outside the target policy")
        if network and not permitted_network:
            _fail("Network access is outside the target policy")

    def start[T](
        self,
        policy: TargetPolicy,
        actual: ObservedEnvironment,
        launch: Callable[[], T],
        *,
        target_kind: str,
        worktree: str,
    ) -> T:
        """Run ``launch`` only after ``inspect`` accepts the environment."""
        self.inspect(policy, actual, target_kind=target_kind, worktree=worktree)
        return launch()


def _fail(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.ISOLATION_VIOLATION,
        category=ErrorCategory.SECURITY,
        message=message,
        hint="Fix the environment and inspect again before starting the process",
    )


def _load_mounts(items: Sequence[MountView]) -> tuple[_Mount, ...] | None:
    parsed: list[_Mount] = []
    seen: dict[tuple[str, str], str] = {}
    for item in items:
        mount = _parse_mount(item)
        if mount is None:
            return None
        key = (mount.source, mount.destination)
        if key in seen and seen[key] != mount.access:
            return None
        seen[key] = mount.access
        parsed.append(mount)
    return tuple(parsed)


def _parse_mount(item: MountView) -> _Mount | None:
    source = _canonical_path(item.source)
    destination = _canonical_path(item.destination)
    if source is None or destination is None or item.access not in {_RO, _RW}:
        return None
    return _Mount(source, destination, item.access)


def _canonical_path(path: str) -> str | None:
    if path == "" or "\x00" in path or not path.startswith("/"):
        return None
    parts: list[str] = []
    for part in path.split("/"):
        if part in {"", "."}:
            continue
        if part == ".." or part.startswith("~"):
            return None
        parts.append(part)
    return "/" + "/".join(parts) if parts else "/"


def _load_env(env: Mapping[str, str]) -> dict[str, str] | None:
    if any(key == "" or "\x00" in key or "\x00" in value for key, value in env.items()):
        return None
    return dict(env)


def _wider_mount(actual: tuple[_Mount, ...], permitted: tuple[_Mount, ...]) -> _Mount | None:
    allowed = {(mount.source, mount.destination): mount.access for mount in permitted}
    for mount in actual:
        access = allowed.get((mount.source, mount.destination))
        if access is None or (mount.access == _RW and access == _RO):
            return mount
    return None


def _wider_env(actual: Mapping[str, str], permitted: Mapping[str, str]) -> str | None:
    return next((key for key, value in actual.items() if permitted.get(key) != value), None)


def inspect_effective(
    expected: EffectiveExpectation, actual: EffectiveEnvironment,
) -> None:
    mounts = _unique_destinations(actual.mounts)
    if mounts.keys() != expected.mounts.keys():
        missing = sorted(expected.mounts.keys() - mounts.keys())
        unexpected = sorted(mounts.keys() - expected.mounts.keys())
        _fail(f"Effective mount set differs from target policy ({missing=}, {unexpected=})")
    for destination, permit in expected.mounts.items():
        found = mounts[destination]
        if (
            found.read_only != permit.read_only
            or found.fs_type not in permit.filesystems
            or (permit.identity is not None and found.identity != permit.identity)
        ):
            _fail("Effective mount properties differ from target policy")
    if actual.env != expected.env or actual.cwd != expected.cwd:
        _fail("Effective environment differs from target policy")
    if actual.network_namespace == expected.parent_network_namespace:
        _fail("Private network namespace is required")

def _unique_destinations(facts: tuple[MountFact, ...]) -> dict[str, MountFact]:
    result: dict[str, MountFact] = {}
    for fact in facts:
        if fact.destination in result:
            _fail("Duplicate effective mount")
        result[fact.destination] = fact
    return result
