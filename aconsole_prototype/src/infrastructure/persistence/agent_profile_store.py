"""Read an allowed agent profile from the settings registry.

H23 checks the selected profile before it reserves a session id. The store
accepts the settings connection opened by D02 and binds the primary key. A
missing or malformed id is a validation refusal, not an empty profile.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from typing import NoReturn, Protocol, TypeGuard

from contracts.web_session import WEB_PROFILE
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_LOOKUP = "SELECT agent_id FROM agent_profiles WHERE agent_id = ?"


class _Query(Protocol):
    def execute(
        self,
        sql: str,
        parameters: Sequence[object] = (),
        /,
    ) -> sqlite3.Cursor: ...


class AgentProfileStore:
    """Allowlist check over the settings ``agent_profiles`` registry."""

    def __init__(self, connection: _Query) -> None:
        self._connection: _Query = connection

    def ensure_allowed(self, profile_id: str) -> None:
        """Return normally when ``profile_id`` is registered or built in, else raise."""
        if profile_id == WEB_PROFILE:
            return
        safe_profile_id = _required_id(profile_id)
        cursor = self._connection.execute(_LOOKUP, (safe_profile_id,))
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
        if raw is None:
            _reject(safe_profile_id)
        if not _is_row(raw) or len(raw) != 1 or raw[0] != safe_profile_id:
            _reject(safe_profile_id)


def _required_id(value: object) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        _reject(value)
    return value


def _reject(profile_id: object) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=f"agent profile '{profile_id}' is not allowed",
        hint="Choose a profile from the settings registry",
        details={"check": "profile", "profile_id": profile_id},
    )


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = ["AgentProfileStore"]
