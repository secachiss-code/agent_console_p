"""Read a saved project root from ``projects_registry``.

D03 defines the primary key ``project_id``, the column ``root_path``, and
the flag ``is_active``. There is no status column. ``find`` receives a
verified access context and a project id. The id is read only when that
context includes it. The read binds the primary key. The result root is
the stored ``root_path``; a path supplied by the caller is not an input.
``is_active`` on the result is the stored 0 or 1 flag mapped to a bool.
A missing id is left unregistered. H23 uses the stored root when it
creates a session.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence, Set
from dataclasses import dataclass
from typing import NoReturn, Protocol, TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_LOOKUP = (
    "SELECT project_id, root_path, is_active "
    "FROM projects_registry WHERE project_id = ?"
)


class _Query(Protocol):
    def execute(
        self,
        sql: str,
        parameters: Sequence[object] = (),
        /,
    ) -> sqlite3.Cursor: ...


ProjectRegistryQuery = _Query


class _VerifiedAccess(Protocol):
    """Projects an already-checked caller is allowed to read."""

    @property
    def project_ids(self) -> Set[str]: ...


@dataclass(frozen=True, slots=True)
class _ProjectRoot:
    """Stored registry identity. ``is_active`` maps the integer flag to bool."""

    project_id: str
    root_path: str
    is_active: bool


class ProjectRegistryStore:
    """Lookup of a saved project root by ``project_id``."""

    def __init__(self, connection: ProjectRegistryQuery) -> None:
        self._connection: ProjectRegistryQuery = connection

    def find(self, access: _VerifiedAccess, project_id: str) -> _ProjectRoot:
        """Return the stored root when ``access`` includes ``project_id``."""
        if project_id not in access.project_ids:
            _reject(
                ErrorCode.ROLE_FORBIDDEN,
                ErrorCategory.SECURITY,
                "Project is outside the verified access context",
                "Request a project id the access context includes",
                "access",
            )
        return _read(self._connection, project_id)


def _read(connection: ProjectRegistryQuery, project_id: str) -> _ProjectRoot:
    cursor = connection.execute(_LOOKUP, (project_id,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        _reject(
            ErrorCode.INVALID_PARAMS,
            ErrorCategory.VALIDATION,
            "Project is not registered",
            "Register the project before reading its root",
            "registry",
        )
    return _root(project_id, raw)


def _root(project_id: str, raw: object) -> _ProjectRoot:
    if not _is_row(raw) or len(raw) != 3:
        _bad_row()
    stored_id = raw[0]
    root_path = raw[1]
    if not isinstance(stored_id, str) or stored_id != project_id:
        _bad_row()
    if not isinstance(root_path, str):
        _bad_row()
    return _ProjectRoot(
        project_id=stored_id,
        root_path=root_path,
        is_active=_active(raw[2]),
    )


def _active(flag: object) -> bool:
    if isinstance(flag, bool) or not isinstance(flag, int):
        _bad_row()
    if flag == 0:
        return False
    if flag == 1:
        return True
    _bad_row()


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _bad_row() -> NoReturn:
    _reject(
        ErrorCode.POLICY_UNSUPPORTED,
        ErrorCategory.INFRA,
        "Project registry row is not readable",
        "Repair the projects_registry row",
        "registry",
    )


def _reject(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    hint: str,
    check: str,
) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        hint=hint,
        details={"check": check},
    )
