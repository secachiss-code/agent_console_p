"""Write token usage idempotently and read committed counters through the project pool."""

from __future__ import annotations

import asyncio
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import replace
from typing import TypeGuard, final

from application.use_cases.token_usage_event import TokenUsageEvent
from application.use_cases.usage_totals import UsageTotals
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.persistence.token_usage_reads import read_totals
from infrastructure.persistence.token_usage_sql import (
    INSERT_EVENT,
    SELECT_BY_FINGERPRINT,
)


@final
class SqliteTokenUsageTelemetry:
    """D16 port over one published project writer and read pool."""

    def __init__(self, writer: SqliteWriterThread, reads: SqliteReadPool) -> None:
        self._writer: SqliteWriterThread = writer
        self._reads: SqliteReadPool = reads

    async def insert_if_absent(
        self,
        fingerprint: str,
        event: TokenUsageEvent,
    ) -> bool:
        stored = _stored(fingerprint, event)
        return await self._writer.submit(
            lambda connection: self.write_if_absent(connection, fingerprint, stored),
        )

    def write_if_absent(
        self,
        connection: sqlite3.Connection,
        fingerprint: str,
        event: TokenUsageEvent,
    ) -> bool:
        """Execute the idempotent statement on an existing writer transaction."""
        return _insert(connection, fingerprint, event)

    async def find_by_fingerprint(
        self,
        fingerprint: str,
    ) -> TokenUsageEvent | None:
        return await asyncio.to_thread(self._find, fingerprint)

    async def usage_totals(self, project_id: str) -> UsageTotals:
        return await asyncio.to_thread(self._totals, project_id)

    async def session_totals(self, project_id: str, session_id: str) -> UsageTotals:
        return await asyncio.to_thread(self._totals, project_id, session_id)

    def _find(self, fingerprint: str) -> TokenUsageEvent | None:
        with self._reads.connection() as connection:
            cursor = connection.execute(SELECT_BY_FINGERPRINT, (fingerprint,))
            try:
                raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            finally:
                cursor.close()
        if raw is None:
            return None
        if not _is_row(raw) or len(raw) != 19:
            raise RuntimeError("token usage row has an unexpected shape")
        return TokenUsageEvent(
            project_id=_text(raw[2]),
            tab_id=_text(raw[7]),
            agent_kind=_text(raw[8]),
            model_name=_text(raw[9]),
            source=_text(raw[10]),
            work_session_id=_optional_text(raw[3]),
            plan_id=_optional_text(raw[4]),
            plan_node_id=_optional_text(raw[5]),
            attempt_no=_optional_int(raw[6]),
            fresh_input_tokens=_int(raw[11]),
            cache_read_tokens=_int(raw[12]),
            cache_write_tokens=_int(raw[13]),
            output_tokens=_int(raw[14]),
            mcp_calls=_int(raw[15]),
            mcp_bytes=_int(raw[16]),
            cost_usd_est=_optional_float(raw[17]),
            recorded_at_epoch_ms=_optional_int(raw[18]),
            event_id=_optional_text(raw[0]),
            fingerprint=_text(raw[1]),
            provider_id=_text(raw[8]),
        )

    def _totals(self, project_id: str, session_id: str | None = None) -> UsageTotals:
        with self._reads.connection() as connection:
            return read_totals(connection, project_id, session_id)


def insert_event(connection: sqlite3.Connection, event: TokenUsageEvent) -> bool:
    """Store one event inside the caller's writer transaction unless it is already there."""
    return _insert(connection, event.fingerprint, _stored(event.fingerprint, event))


def _insert(connection: sqlite3.Connection, fingerprint: str, event: TokenUsageEvent) -> bool:
    with closing(connection.execute(INSERT_EVENT, _values(fingerprint, event))) as cursor:
        return cursor.rowcount == 1


def _stored(fingerprint: str, event: TokenUsageEvent) -> TokenUsageEvent:
    recorded = event.recorded_at_epoch_ms
    return replace(event, event_id=event.event_id or _mint_event_id(), fingerprint=fingerprint,
                   recorded_at_epoch_ms=_now_ms() if recorded is None else recorded)


def _values(fingerprint: str, event: TokenUsageEvent) -> tuple[object, ...]:
    return (
        event.event_id,
        fingerprint,
        event.project_id,
        event.work_session_id,
        event.plan_id,
        event.plan_node_id,
        event.attempt_no,
        event.tab_id,
        event.agent_kind,
        event.model_name,
        event.source,
        event.fresh_input_tokens,
        event.cache_read_tokens,
        event.cache_write_tokens,
        event.output_tokens,
        event.mcp_calls,
        event.mcp_bytes,
        event.cost_usd_est,
        event.recorded_at_epoch_ms,
        event.provider_session_id,
        event.provider_request_key,
        None if event.requests_known is None else int(event.requests_known),
    )


def _mint_event_id() -> str:
    return f"tok_{uuid.uuid7().hex}"


def _now_ms() -> int:
    return time.time_ns() // 1_000_000


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _optional_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


__all__ = ["SqliteTokenUsageTelemetry", "insert_event"]
