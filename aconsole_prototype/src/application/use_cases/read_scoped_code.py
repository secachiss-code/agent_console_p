"""Read a bounded line range from a source file inside the confirmed scope.

I24 is the read side of the G7 file context. The caller supplies an already
confirmed principal. The use case canonicalizes the project-relative path,
checks the declared component scope, and resolves the actual location against
the principal's root before the reader is invoked. The reader is a scoped file
opener: it re-checks the bound root and performs the only file I/O.

Line numbers are 1-based and inclusive. The reader selects ``first_line``
through ``last_line`` and then limits the selected UTF-8 bytes to ``byte_cap``
on a code-point boundary, so a multibyte character is never split. A cap that
shortens the requested range is reported by :attr:`CodeSlice.truncated`.

A path containing ``..``, an absolute path, a NUL byte, or a backslash is
refused before I/O. A symlink whose target leaves the root is refused by the
root check before the reader reads any bytes. An empty declared scope admits
no file.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import NoReturn, Protocol, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.path_sanitizer import PathSanitizer
from domain.policies.scope_policy import ScopePolicy

_UTF8_MAX_BYTES = 4
_MISSING = object()


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project whose source tree may be read."""
        ...

    @property
    def root(self) -> str:
        """The worktree root the scoped reader is bound to."""
        ...

    @property
    def scope(self) -> Sequence[str]:
        """Project-relative path prefixes this caller may read."""
        ...


@dataclass(frozen=True, slots=True)
class CodeSlice:
    """An exact line range, capped on a UTF-8 code-point boundary.

    ``first_line`` and ``last_line`` are 1-based and inclusive. When the file
    ends earlier, ``last_line`` is clamped to the last line that exists. When
    no requested line exists, ``last_line`` is ``first_line - 1``. ``text``
    keeps the source line terminators of the selected range.
    """

    path: str
    first_line: int
    last_line: int
    text: str
    byte_count: int = 0
    truncated: bool = False

    @property
    def content(self) -> str:
        """Alias for the slice text."""
        return self.text

    @property
    def start_line(self) -> int:
        """Alias for the 1-based first line."""
        return self.first_line

    @property
    def end_line(self) -> int:
        """Alias for the 1-based last included line."""
        return self.last_line

    @property
    def lines(self) -> tuple[str, ...]:
        """The selected text split into lines without their terminators."""
        return tuple(self.text.splitlines())

    @property
    def is_empty(self) -> bool:
        """Whether the cap or the file left no selected bytes."""
        return not self.text


class ScopedCodeReader(Protocol):
    """A root-bound file opener that returns one bounded code slice."""

    def read_lines(
        self,
        canonical_path: str,
        first_line: int,
        last_line: int,
        byte_cap: int,
    ) -> CodeSlice:
        """Return lines ``first_line..last_line`` from ``canonical_path``."""
        ...


@final
class ReadScopedCode:
    """Validate scope, then delegate the bounded read to a scoped opener."""

    def __init__(self, reader: ScopedCodeReader) -> None:
        self._reader: ScopedCodeReader = reader

    def read(
        self,
        principal: Principal,
        path: str,
        first_line: int,
        last_line: int,
        byte_cap: int,
    ) -> CodeSlice:
        """Return the requested slice only when the path stays in scope."""
        project_id = _validated_project(principal)
        root = _validated_root(principal)
        first, last = _validated_range(first_line, last_line)
        cap = _validated_cap(byte_cap)
        canonical = _canonical_relative(path)
        _require_scope(principal, canonical)
        try:
            resolved = _within_root(root, canonical)
            if resolved != canonical:
                _require_scope(principal, resolved)
            result = self._reader.read_lines(resolved, first, last, cap)
            return _bounded_result(result, resolved, cap, project_id)
        except AconsoleError:
            raise
        except UnicodeError as error:
            raise _read_failed(project_id, kind="code_slice_encoding_error") from error
        except OSError as error:
            raise _read_failed(project_id, kind="code_slice_read_error") from error


def read(
    principal: Principal,
    path: str,
    first_line: int,
    last_line: int,
    byte_cap: int,
    *,
    reader: ScopedCodeReader,
) -> CodeSlice:
    """Module-level form of :meth:`ReadScopedCode.read`."""
    return ReadScopedCode(reader).read(principal, path, first_line, last_line, byte_cap)


def _validated_project(principal: object) -> str:
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a confirmed project", field="project_id")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None:
        try:
            allowed = project_id in access
        except TypeError:
            allowed = False
        if not allowed:
            raise AconsoleError(
                code=ErrorCode.INGEST_UNAUTHORIZED,
                category=ErrorCategory.SECURITY,
                message=f"principal cannot read project {project_id}",
                details={"check": "project", "project_id": project_id},
            )
    return project_id


def _validated_root(principal: object) -> str:
    raw = getattr(principal, "root", None)
    if raw is None:
        raw = getattr(principal, "root_path", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        _invalid("principal must name a project root", field="root")
    return raw


def _validated_range(first_line: object, last_line: object) -> tuple[int, int]:
    first = _positive_int(first_line, field="first_line")
    last = _positive_int(last_line, field="last_line")
    if last < first:
        _invalid("last_line must be greater than or equal to first_line", field="last_line")
    return first, last


def _validated_cap(byte_cap: object) -> int:
    return _positive_int(byte_cap, field="byte_cap")


def _positive_int(value: object, *, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        _invalid(f"{field} must be a positive integer", field=field)
    return value


def _canonical_relative(path: object) -> str:
    if not isinstance(path, str) or not path or "\x00" in path:
        _invalid("path must be a non-empty relative string", field="path")
    if "\\" in path:
        _scope_violation(
            "Path must use '/' separators",
            category=ErrorCategory.SECURITY,
        )
    if path.startswith(("/", "~")) or PurePosixPath(path).is_absolute():
        _scope_violation(
            "Path must be project-relative",
            category=ErrorCategory.SECURITY,
        )
    components = ScopePolicy.normalize_prefix(path)
    if not components:
        _invalid("path must name a file", field="path")
    return "/".join(components)


def _within_root(root: str, canonical_path: str) -> str:
    """Resolve a canonical path and reject a symlink target outside the root."""
    return PathSanitizer.within_root(root, canonical_path)


def _require_scope(principal: object, canonical_path: str) -> None:
    raw = getattr(principal, "scope", _MISSING)
    if raw is _MISSING:
        return
    if isinstance(raw, str) or not isinstance(raw, Sequence):
        _invalid("principal scope must be a sequence of paths", field="scope")
    scope: list[str] = []
    for item in raw:
        if not isinstance(item, str):
            _invalid("principal scope must contain only paths", field="scope")
        scope.append(item)
    if not scope:
        _scope_violation(
            f"Path '{canonical_path}' is outside the empty confirmed scope",
            category=ErrorCategory.DOMAIN,
        )
    if not ScopePolicy.scope_contains(scope, (canonical_path,)):
        _scope_violation(
            f"Path '{canonical_path}' is outside the confirmed project scope",
            category=ErrorCategory.DOMAIN,
        )


def _bounded_result(
    result: object,
    canonical_path: str,
    byte_cap: int,
    project_id: str,
) -> CodeSlice:
    if not isinstance(result, CodeSlice):
        raise _read_failed(project_id, kind="code_slice_contract_error")
    text = result.text
    encoded = text.encode("utf-8")
    truncated = result.truncated
    if len(encoded) > byte_cap:
        encoded = _truncate_utf8(encoded, byte_cap)
        text = encoded.decode("utf-8")
        truncated = True
    return CodeSlice(
        path=canonical_path,
        first_line=result.first_line,
        last_line=result.last_line,
        text=text,
        byte_count=len(encoded),
        truncated=truncated,
    )


def _truncate_utf8(data: bytes, cap: int) -> bytes:
    """Cut ``data`` to ``cap`` bytes without leaving a partial code point."""
    if len(data) <= cap:
        return data
    end = cap
    while end > 0 and (data[end] & 0xC0) == 0x80:
        end -= 1
    return data[:end]


def _read_failed(project_id: str, *, kind: str) -> AconsoleError:
    details = {"kind": kind}
    if project_id:
        details["project_id"] = project_id
    return AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="Code slice could not be read",
        retryable=True,
        hint="Check that the scoped file exists and contains UTF-8 text",
        details=details,
    )


def _invalid(message: str, *, field: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": field},
    )


def _scope_violation(message: str, *, category: ErrorCategory) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.SCOPE_VIOLATION,
        category=category,
        message=message,
        hint="Read only a canonical path inside the confirmed scope",
        details={"check": "scope"},
    )


__all__ = [
    "CodeSlice",
    "Principal",
    "ReadScopedCode",
    "ScopedCodeReader",
    "read",
]
