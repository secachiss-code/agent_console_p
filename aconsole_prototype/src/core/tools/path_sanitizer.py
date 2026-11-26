from __future__ import annotations

from pathlib import Path

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


class PathSanitizer:
    """Resolve a candidate path and reject anything outside the worktree root."""

    @staticmethod
    def within_root(root: str, candidate: str) -> str:
        if "\x00" in root or "\x00" in candidate:
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message="Path contains a NUL byte",
            )
        root_path = Path(root).resolve()
        raw = Path(candidate)
        full = raw if raw.is_absolute() else root_path / raw
        resolved = full.resolve()
        if not resolved.is_relative_to(root_path):
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message=f"Path '{candidate}' escapes root '{root}'",
            )
        return resolved.relative_to(root_path).as_posix()
