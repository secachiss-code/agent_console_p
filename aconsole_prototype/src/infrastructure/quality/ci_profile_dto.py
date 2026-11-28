from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol


class CiCommandPolicy(Protocol):
    """Programs and sandboxes the caller allows in ``.aconsole/ci.toml``."""

    def allowed_programs(self) -> Collection[str]: ...

    def allowed_sandboxes(self) -> Collection[str]: ...


@dataclass(frozen=True, slots=True)
class CiStage:
    """One allowlisted command. ``argv`` is the exec vector, never a shell line."""

    name: str
    stack: str
    argv: tuple[str, ...]
    sandbox: str


@dataclass(frozen=True, slots=True)
class CiProfile:
    """Verified profile. An executor runs ``stage.argv`` without joining or splitting."""

    version: int
    fail_fast: bool
    stages: tuple[CiStage, ...]
