"""Raw result and object-id validation for trusted Git commands."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NoReturn

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class GitResult:
    """The raw result of one trusted Git command."""

    argv: tuple[str, ...]
    returncode: int
    stdout: bytes
    stderr: bytes

    @property
    def text(self) -> str:
        return self.stdout.decode("utf-8", "replace")

    @property
    def oid(self) -> str:
        return require_oid(self.text)


def require_oid(text: str) -> str:
    """Validate one full lower-case SHA-1 or SHA-256 object id."""
    oid = text.strip()
    if len(oid) not in {40, 64} or any(char not in "0123456789abcdef" for char in oid):
        fail("Git returned an unusable object id", ())
    return oid


def fail(message: str, argv: Sequence[str]) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.GIT_COMMAND_FAILED,
        category=ErrorCategory.INFRA,
        message=message,
        hint="Use only allowlisted Git plumbing with trusted configuration",
        details={"check": "git", "argv": tuple(argv)},
    )


__all__ = ["GitResult", "fail", "require_oid"]
