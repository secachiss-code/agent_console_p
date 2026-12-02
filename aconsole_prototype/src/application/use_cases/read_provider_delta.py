"""Collect provider messages after the confirmed cursor for one session.

The saved cursor is owned by ``(session_id, provider_id)`` and is never
advanced by a read: a read returns the ordered tail plus ``proposed_next``. ACK
verifies project and session scope, the cursor provider, and monotonicity
before one compare-and-set advances the store. Two reads before ACK therefore
return the same tail; the read after ACK is empty. A cursor belonging to
another provider leaves this provider's saved position untouched.
"""

from __future__ import annotations

import inspect
from typing import final

from application.use_cases.read_provider_delta_dto import ProviderDelta
from application.use_cases.read_provider_delta_errors import (
    cursor_conflict,
    read_failed,
    stale_cursor,
)
from application.use_cases.read_provider_delta_protocol import (
    Principal,
    ProviderCursorStore,
    SessionMessageReader,
)
from application.use_cases.read_provider_delta_validation import (
    authorize,
    confirmed_cursor,
    ordered_messages,
    required_id,
    session_scope,
    validated_cursor,
)
from application.use_cases.route_model_profile_dto import ProviderCursor


@final
class ReadProviderDelta:
    """Read one provider tail and advance its cursor only on explicit ACK."""

    def __init__(
        self,
        messages: SessionMessageReader,
        cursors: ProviderCursorStore,
    ) -> None:
        self._messages: SessionMessageReader = messages
        self._cursors: ProviderCursorStore = cursors

    async def read_delta(
        self,
        principal: Principal,
        session_id: str,
        provider_id: str,
        cursor: ProviderCursor | None = None,
    ) -> ProviderDelta:
        """Return messages after the confirmed cursor without moving it."""
        return await _read_delta(
            principal,
            session_id,
            provider_id,
            cursor,
            messages=self._messages,
            cursors=self._cursors,
        )

    async def acknowledge(
        self,
        principal: Principal,
        session_id: str,
        provider_id: str,
        cursor: ProviderCursor,
    ) -> ProviderCursor:
        """Advance the saved cursor after confirmed delivery."""
        return await _acknowledge(
            principal,
            session_id,
            provider_id,
            cursor,
            cursors=self._cursors,
        )


async def read_delta(
    principal: Principal,
    session_id: str,
    provider_id: str,
    cursor: ProviderCursor | None = None,
    *,
    messages: SessionMessageReader,
    cursors: ProviderCursorStore,
) -> ProviderDelta:
    """Module-level form of :meth:`ReadProviderDelta.read_delta`."""
    return await _read_delta(
        principal,
        session_id,
        provider_id,
        cursor,
        messages=messages,
        cursors=cursors,
    )


async def acknowledge(
    principal: Principal,
    session_id: str,
    provider_id: str,
    cursor: ProviderCursor,
    *,
    cursors: ProviderCursorStore,
) -> ProviderCursor:
    """Module-level form of :meth:`ReadProviderDelta.acknowledge`."""
    return await _acknowledge(
        principal,
        session_id,
        provider_id,
        cursor,
        cursors=cursors,
    )


async def _read_delta(
    principal: Principal,
    session_id: str,
    provider_id: str,
    cursor: ProviderCursor | None,
    *,
    messages: SessionMessageReader,
    cursors: ProviderCursorStore,
) -> ProviderDelta:
    project_id = authorize(principal, reader=messages, store=cursors)
    safe_session = required_id(session_id, "session_id")
    safe_provider = required_id(provider_id, "provider_id")
    await session_scope(cursors, safe_session, project_id)
    confirmed = await confirmed_cursor(cursors, safe_session, safe_provider)
    requested = None if cursor is None else validated_cursor(cursor, safe_provider)
    start = confirmed if confirmed is not None else requested
    raw = messages.read_after(safe_session, start)
    if inspect.isawaitable(raw):
        raw = await raw
    selected = ordered_messages(raw, safe_session, safe_provider)
    proposed = ProviderCursor(safe_provider, selected[-1].cursor) if selected else start
    return ProviderDelta(
        session_id=safe_session,
        provider_id=safe_provider,
        messages=selected,
        proposed_next=proposed,
        confirmed_cursor=confirmed,
    )


async def _acknowledge(
    principal: Principal,
    session_id: str,
    provider_id: str,
    cursor: ProviderCursor,
    *,
    cursors: ProviderCursorStore,
) -> ProviderCursor:
    project_id = authorize(principal, store=cursors)
    safe_session = required_id(session_id, "session_id")
    safe_provider = required_id(provider_id, "provider_id")
    await session_scope(cursors, safe_session, project_id)
    target = validated_cursor(cursor, safe_provider)
    current = await confirmed_cursor(cursors, safe_session, safe_provider)
    if current is not None:
        if target.cursor < current.cursor:
            stale_cursor()
        if target.cursor == current.cursor:
            return current
    expected = None if current is None else current.cursor
    advanced = cursors.advance_cursor(
        safe_session,
        safe_provider,
        expected,
        target.cursor,
    )
    if inspect.isawaitable(advanced):
        advanced = await advanced
    if advanced is not True:
        if advanced is not False:
            read_failed("provider cursor store returned an unknown value")
        latest = await confirmed_cursor(cursors, safe_session, safe_provider)
        if latest is not None and latest.cursor == target.cursor:
            return latest
        cursor_conflict()
    return target


__all__ = [
    "Principal",
    "ProviderCursor",
    "ProviderCursorStore",
    "ProviderDelta",
    "ReadProviderDelta",
    "SessionMessageReader",
    "acknowledge",
    "read_delta",
]
