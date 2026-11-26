from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class _MountFact:
    destination: str
    fs_type: str
    read_only: bool
    identity: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _EffectiveEnvironment:
    mounts: tuple[_MountFact, ...]
    env: tuple[tuple[str, str], ...]
    network_namespace: tuple[int, int]
    cwd: str


@dataclass(frozen=True, slots=True)
class _MountPermit:
    read_only: bool
    filesystems: frozenset[str]
    identity: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _EffectiveExpectation:
    mounts: Mapping[str, _MountPermit]
    env: tuple[tuple[str, str], ...]
    cwd: str
    parent_network_namespace: tuple[int, int]


MountFact = _MountFact
EffectiveEnvironment = _EffectiveEnvironment
MountPermit = _MountPermit
EffectiveExpectation = _EffectiveExpectation
