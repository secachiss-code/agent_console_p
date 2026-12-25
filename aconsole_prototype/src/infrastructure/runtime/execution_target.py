from dataclasses import dataclass
from pathlib import Path
from typing import Literal

type TargetKind = Literal["agent", "analysis", "verifier"]
type Access = Literal["ro", "rw"]


@dataclass(frozen=True, slots=True)
class _MountSpec:
    source: Path
    destination: str
    access: Access


MountSpec = _MountSpec


@dataclass(frozen=True, slots=True)
class ExecutionTarget:
    kind: TargetKind
    worktree: Path
    bind_mounts: tuple[MountSpec, ...]
    env: tuple[tuple[str, str], ...]
    cwd: str
    allowed_programs: frozenset[str]
    private_network: bool


def build_target(
    kind: TargetKind, worktree: Path, *,
    runtime_mounts: tuple[MountSpec, ...],
    allowed_programs: frozenset[str],
    profile_env: tuple[tuple[str, str], ...] = (),
) -> ExecutionTarget:
    root = worktree.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("worktree must be a directory")
    access: Access = "rw" if kind == "agent" else "ro"
    defaults = {"HOME": "/home/aconsole", "PATH": "/usr/bin", "LC_ALL": "C"}
    env = _merge_allowed_env(kind, defaults, profile_env)
    mounts = (*runtime_mounts, MountSpec(root, "/work", access))
    _validate_mounts(mounts)
    return ExecutionTarget(
        kind, root, mounts, tuple(sorted(env.items())), "/work", allowed_programs, True,
    )

def _merge_allowed_env(
    kind: TargetKind, defaults: dict[str, str], profile_env: tuple[tuple[str, str], ...],
) -> dict[str, str]:
    env = defaults.copy()
    for name, value in profile_env:
        if kind != "agent" or name not in {"TERM", "COLORTERM", "ACONSOLE_TAB_ID"}:
            raise ValueError("environment variable outside target policy")
        if name in env or "\x00" in value:
            raise ValueError("invalid or duplicate environment value")
        env[name] = value
    return env


def _validate_mounts(mounts: tuple[MountSpec, ...]) -> None:
    known: set[Path] = set()
    reserved = tuple(Path("/", name) for name in ("proc", "dev", "tmp", "home", "control"))
    for mount in mounts:
        path = Path(mount.destination)
        if str(path) != mount.destination or not path.is_absolute() or ".." in path.parts:
            raise ValueError("invalid mount destination")
        if path == Path("/") or any(path == item or item in path.parents for item in reserved):
            raise ValueError("reserved mount destination")
        if any(path == item or item in path.parents or path in item.parents for item in known):
            raise ValueError("overlapping mount destinations")
        if mount.destination != "/work" and mount.access != "ro":
            raise ValueError("runtime mount must be read-only")
        known.add(path)
