"""Read one project-owned diff as bounded UTF-8 bytes.

``diff_ref`` is the project-relative POSIX path of a stored unified diff. The
reader is bound to one project and rejects another project before any file is
opened. The path is canonicalized, checked against the optional declared
scope, and resolved under the worktree root so a parent segment or a symlink
cannot escape the project. The only file operation is a read; Git refs, the
index, and the worktree are never changed.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.path_sanitizer import PathSanitizer
from domain.policies.scope_policy import ScopePolicy

_DEFAULT_CAP = 256 * 1024


@final
class ScopedDiffReader:
    """A root-bound reader for one project's stored diff files."""

    def __init__(
        self,
        project_id: str,
        root: str | Path,
        *,
        scope: Sequence[str] | None = None,
        byte_cap: int = _DEFAULT_CAP,
    ) -> None:
        if not project_id or "\x00" in project_id:
            raise ValueError("project_id must be a non-empty string")
        if byte_cap < 1:
            raise ValueError("byte_cap must be a positive integer")
        self._project_id: str = project_id
        self._root: str = str(Path(root).resolve())
        self._scope: tuple[str, ...] | None = (
            None if scope is None else tuple(name for name in scope if name)
        )
        self._byte_cap: int = byte_cap

    @property
    def project_id(self) -> str:
        """The one project this reader may serve."""
        return self._project_id

    def read(self, project_id: str, diff_ref: str) -> str:
        """Return the stored diff for ``project_id`` without changing the tree."""
        if project_id != self._project_id:
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message=f"diff reader for project {self._project_id} cannot serve {project_id}",
                details={"check": "project", "project_id": project_id},
            )
        canonical = _relative(diff_ref)
        if self._scope is not None:
            _require_scope(self._scope, canonical)
        try:
            resolved = PathSanitizer.within_root(self._root, canonical)
            if resolved != canonical:
                if self._scope is not None:
                    _require_scope(self._scope, resolved)
            data = (Path(self._root) / resolved).read_bytes()
        except AconsoleError:
            raise
        except OSError as error:
            _read_failed(self._project_id, type(error).__name__)
        if len(data) > self._byte_cap:
            raise AconsoleError(
                code=ErrorCode.RESPONSE_TOO_LARGE,
                category=ErrorCategory.VALIDATION,
                message="diff exceeds the review export budget",
                details={"check": "diff_size", "byte_cap": self._byte_cap},
            )
        try:
            return data.decode("utf-8", "strict")
        except UnicodeDecodeError as error:
            raise AconsoleError(
                code=ErrorCode.INVALID_PARAMS,
                category=ErrorCategory.VALIDATION,
                message="diff must be UTF-8 text",
                details={"check": "diff_encoding"},
            ) from error


def _relative(diff_ref: object) -> str:
    if not isinstance(diff_ref, str) or not diff_ref or "\x00" in diff_ref:
        _invalid("diff_ref must be a non-empty relative string")
    if "\\" in diff_ref or diff_ref.startswith(("/", "~")):
        _scope_violation("diff_ref must be a project-relative POSIX path")
    components = ScopePolicy.normalize_prefix(diff_ref)
    if not components:
        _invalid("diff_ref must name a stored diff file")
    return "/".join(components)


def _require_scope(scope: Sequence[str], canonical: str) -> None:
    if not ScopePolicy.scope_contains(scope, (canonical,)):
        _scope_violation(f"diff '{canonical}' is outside the confirmed scope")


def _read_failed(project_id: str, reason: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="stored diff could not be read",
        retryable=True,
        hint="Check that the diff path exists inside the project worktree",
        details={"check": "diff_read", "project_id": project_id, "reason": reason},
    )


def _invalid(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": "diff_ref"},
    )


def _scope_violation(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=ErrorCategory.SECURITY,
        message=message,
        hint="Read only a diff stored inside the confirmed project scope",
        details={"check": "scope"},
    )


__all__ = ["ScopedDiffReader"]
