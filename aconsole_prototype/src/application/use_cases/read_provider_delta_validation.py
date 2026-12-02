"""Validation, scope, and ordering helpers for the K09 provider delta.

The use case never trusts a reader's ordering or a caller's identifiers. Every
identifier is checked before a port is called; messages outside the requested
session and provider are dropped; duplicate ids or cursors are refused; and a
foreign session is rejected before ACK can compare tokens.
"""

from __future__ import annotations

import inspect
from collections.abc import Sequence

from application.use_cases.read_provider_delta_dto import ProviderMessage
from application.use_cases.read_provider_delta_errors import (
    invalid,
    read_failed,
    unauthorized,
)
from application.use_cases.read_provider_delta_protocol import (
    Principal,
    ProviderCursorStore,
)
from application.use_cases.route_model_profile_dto import ProviderCursor


def authorize(
    principal: Principal,
    *,
    reader: object = None,
    store: object = None,
) -> str:
    """Return the confirmed project or refuse the caller before any read."""
    raw = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        invalid("principal must name a confirmed project", check="project")
    project_id = raw.strip()
    access = getattr(principal, "project_ids", None)
    if access is not None and project_id not in access:
        unauthorized(
            f"principal cannot read sessions for project {project_id}",
            check="project",
            project_id=project_id,
        )
    for port in (reader, store):
        scoped = getattr(port, "project_id", "")
        if isinstance(scoped, str) and scoped and scoped != project_id:
            unauthorized(
                f"provider delta port for project {scoped} cannot serve {project_id}",
                check="project",
                project_id=project_id,
            )
    return project_id


async def session_scope(
    store: ProviderCursorStore,
    session_id: str,
    project_id: str,
) -> None:
    """Reject an unknown session or one owned by another project."""
    raw = store.session_project(session_id)
    if inspect.isawaitable(raw):
        raw = await raw
    if raw is None:
        invalid("session is not available in this project", check="session")
    if not raw:
        read_failed("session scope could not be read")
    if raw != project_id:
        unauthorized(
            f"session {session_id} belongs to another project",
            check="session",
            project_id=project_id,
        )


async def confirmed_cursor(
    store: ProviderCursorStore,
    session_id: str,
    provider_id: str,
) -> ProviderCursor | None:
    """Read the saved position without advancing it."""
    raw = store.read_cursor(session_id, provider_id)
    if inspect.isawaitable(raw):
        raw = await raw
    if raw is None:
        return None
    if not raw or "\x00" in raw:
        read_failed("saved provider cursor is not a valid token")
    return ProviderCursor(provider_id, raw)


def validated_cursor(value: object, provider_id: str) -> ProviderCursor:
    """Return a non-empty cursor that belongs to ``provider_id``."""
    if not isinstance(value, ProviderCursor):
        invalid("cursor must be a ProviderCursor", check="cursor")
    if value.provider_id != provider_id:
        invalid("cursor belongs to another provider", check="provider")
    _ = required_id(value.cursor, "cursor")
    return value


def ordered_messages(
    raw: object,
    session_id: str,
    provider_id: str,
) -> tuple[ProviderMessage, ...]:
    """Filter one provider and sort the reader's tail deterministically."""
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray)):
        read_failed("message reader returned an unknown value")
    by_id: dict[str, str] = {}
    by_cursor: dict[str, str] = {}
    selected: list[ProviderMessage] = []
    for item in raw:
        if not isinstance(item, ProviderMessage):
            read_failed("message reader returned an unknown item")
        if item.session_id != session_id or item.provider_id != provider_id:
            continue
        cursor = required_id(item.cursor, "message_cursor")
        previous_cursor = by_id.get(item.message_id)
        if previous_cursor is not None:
            if previous_cursor != cursor:
                read_failed("message reader returned one id with two cursors")
            continue
        previous_id = by_cursor.get(cursor)
        if previous_id is not None and previous_id != item.message_id:
            read_failed("message reader returned one cursor for two ids")
        by_id[item.message_id] = cursor
        by_cursor[cursor] = item.message_id
        selected.append(item)
    selected.sort(key=lambda message: (message.sequence, message.cursor, message.message_id))
    return tuple(selected)


def required_id(value: object, field: str) -> str:
    """Return a non-empty identifier without NUL or raise a validation error."""
    if not isinstance(value, str) or not value or "\x00" in value:
        invalid(f"{field} must be a non-empty string", check=field)
    return value


__all__ = [
    "authorize",
    "confirmed_cursor",
    "ordered_messages",
    "required_id",
    "session_scope",
    "validated_cursor",
]
