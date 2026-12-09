"""Turn Claude transcripts and Codex rollouts into D16 token usage facts.

Claude Code writes one JSONL line per content block of an assistant message;
every line of a finished message (``stop_reason`` set) repeats the final
``usage`` of that API request, so the message id identifies the fact. Codex
writes ``event_msg/token_count`` with ``last_token_usage`` for each request;
the rollout id plus the ordinal of a changed ``total_token_usage`` identifies
it. Codex ``input_tokens`` includes cached input, so fresh input is the
difference. Files are append-only: the reader keeps a byte offset per file and
consumes only complete lines.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypeGuard, final

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageLogSource

_MAX_READ = 64 << 20


@dataclass(slots=True)
class _Cursor:
    offset: int = 0
    ordinal: int = 0
    last_total: object = None
    model: str = ""
    provider_session: str = ""
    seen: set[str] = field(default_factory=set[str])


@final
class UsageLogReader:
    """Incremental reader; one instance per daemon keeps offsets per file."""

    def __init__(self) -> None:
        self._cursors: dict[tuple[str, str], _Cursor] = {}

    def read(self, source: UsageLogSource, project_id: str) -> tuple[TokenUsageEvent, ...]:
        cursor = self._cursors.setdefault((source.path, source.session_id), _Cursor())
        try:
            with Path(source.path).open("rb") as stream:
                _ = stream.seek(cursor.offset)
                chunk = stream.read(_MAX_READ)
        except OSError:
            return ()
        end = chunk.rfind(b"\n") + 1
        cursor.offset += end
        records = [_json(line) for line in chunk[:end].splitlines()]
        rows = [row for row in records if row is not None]
        if source.kind is UsageLogKind.CLAUDE_TRANSCRIPT:
            return _claude(rows, cursor, source, project_id)
        return _codex(rows, cursor, source, project_id)


def _claude(
    rows: list[dict[str, object]], cursor: _Cursor, source: UsageLogSource, project: str,
) -> tuple[TokenUsageEvent, ...]:
    events: list[TokenUsageEvent] = []
    for row in rows:
        message = row.get("message")
        if row.get("type") != "assistant" or not _object(message):
            continue
        usage, message_id = message.get("usage"), message.get("id")
        if not _object(usage) or not isinstance(message_id, str) or not message.get("stop_reason"):
            continue
        if message_id in cursor.seen:
            continue
        cursor.seen.add(message_id)
        events.append(_event(
            source, project, "claude", _text(message.get("model")),
            upstream=message_id, provider_session=_text(row.get("sessionId")),
            fresh=_count(usage.get("input_tokens")),
            cache_read=_count(usage.get("cache_read_input_tokens")),
            cache_write=_count(usage.get("cache_creation_input_tokens")),
            output=_count(usage.get("output_tokens")), at=row.get("timestamp"),
        ))
    return tuple(events)


def _codex(
    rows: list[dict[str, object]], cursor: _Cursor, source: UsageLogSource, project: str,
) -> tuple[TokenUsageEvent, ...]:
    events: list[TokenUsageEvent] = []
    for row in rows:
        payload = row.get("payload")
        if not _object(payload):
            continue
        if row.get("type") == "session_meta":
            cursor.provider_session = _text(payload.get("id"))
        elif row.get("type") == "turn_context":
            cursor.model = _text(payload.get("model")) or cursor.model
        elif row.get("type") == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            if not _object(info) or not _object(last := info.get("last_token_usage")):
                continue
            total = info.get("total_token_usage")
            if total == cursor.last_total:
                continue
            cursor.last_total = total
            cursor.ordinal += 1
            cached = _count(last.get("cached_input_tokens"))
            events.append(_event(
                source, project, "codex", cursor.model,
                upstream=f"{cursor.provider_session}:{cursor.ordinal}",
                provider_session=cursor.provider_session,
                fresh=max(_count(last.get("input_tokens")) - cached, 0), cache_read=cached,
                cache_write=_count(last.get("cache_write_input_tokens")),
                output=_count(last.get("output_tokens")), at=row.get("timestamp"),
            ))
    return tuple(events)


def _event(
    source: UsageLogSource, project: str, agent: str, model: str, *, upstream: str,
    provider_session: str, fresh: int, cache_read: int, cache_write: int, output: int,
    at: object,
) -> TokenUsageEvent:
    return TokenUsageEvent(
        project_id=project, tab_id=source.session_id, work_session_id=source.session_id,
        agent_kind=agent, model_name=model or "unknown", source="usage_log",
        upstream_event_id=upstream, provider_session_id=provider_session or None,
        fresh_input_tokens=fresh, cache_read_tokens=cache_read, cache_write_tokens=cache_write,
        output_tokens=output, recorded_at_epoch_ms=_epoch_ms(at),
    )


def _json(line: bytes) -> dict[str, object] | None:
    try:
        value: object = json.loads(line)  # pyright: ignore[reportAny]
    except ValueError:
        return None
    return value if _object(value) else None


def _object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _epoch_ms(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except ValueError:
        return None
