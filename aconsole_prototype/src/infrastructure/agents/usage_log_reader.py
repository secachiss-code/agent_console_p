"""Turn Claude transcripts and Codex rollouts into D16 token usage facts.

Claude Code writes one JSONL line per content block of an assistant message;
every line of a finished message (``stop_reason`` set) repeats the final
``usage`` of that API request, so the message id identifies the fact. Codex
writes ``event_msg/token_count`` with ``last_token_usage`` for each request;
the rollout id plus the ordinal of a changed ``total_token_usage`` identifies
it. The rollout of a Codex subagent also repeats the metadata of its parent,
so the id comes from the binding, not from the file. Codex ``input_tokens``
includes cached input, so fresh input is the difference. Files are
append-only: a read starts at the confirmed byte offset, consumes only complete
lines and returns the next position, which the caller saves with the events.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import TypeGuard

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_log_dto import (
    UsageBatch,
    UsageCursor,
    UsageLogKind,
    UsageSource,
)
from infrastructure.agents.usage_source_error import UsageSourceError

_MAX_READ = 64 << 20


def read_log(
    source: UsageSource, path: Path, project_id: str, cursor: UsageCursor,
) -> UsageBatch:
    """Read the complete lines after ``cursor``; a file that shrank is read from the start."""
    try:
        with path.open("rb") as stream:
            if path.stat().st_size < cursor.offset:
                cursor = UsageCursor()
            _ = stream.seek(cursor.offset)
            chunk = stream.read(_MAX_READ)
    except FileNotFoundError as error:
        raise UsageSourceError(f"The log {path} does not exist", missing=True) from error
    except OSError as error:
        raise UsageSourceError(f"Could not read {path}: {error.strerror}") from error
    end = chunk.rfind(b"\n") + 1
    rows = [row for line in chunk[:end].splitlines() if (row := _json(line)) is not None]
    moved = msgspec.structs.replace(cursor, offset=cursor.offset + end)
    more = len(chunk) == _MAX_READ and end > 0
    if source.kind is UsageLogKind.CLAUDE_TRANSCRIPT:
        return UsageBatch(_claude(rows, source, project_id), moved, more)
    events, moved = _codex(rows, moved, source, project_id)
    return UsageBatch(events, moved, more)


def usage_event(
    source: UsageSource, project: str, model: str, *, upstream: str, provider_session: str,
    fresh: int, cache_read: int, cache_write: int, output: int, at_ms: int | None,
) -> TokenUsageEvent:
    return TokenUsageEvent(
        project_id=project, tab_id=source.session_id, work_session_id=source.session_id,
        agent_kind=source.kind.value, model_name=model or "unknown", source="usage_log",
        upstream_event_id=upstream, provider_session_id=provider_session or None,
        fresh_input_tokens=fresh, cache_read_tokens=cache_read, cache_write_tokens=cache_write,
        output_tokens=output, recorded_at_epoch_ms=at_ms,
    )


def _claude(
    rows: list[dict[str, object]], source: UsageSource, project: str,
) -> tuple[TokenUsageEvent, ...]:
    events: dict[str, TokenUsageEvent] = {}
    for row in rows:
        message = row.get("message")
        if row.get("type") != "assistant" or not is_object(message):
            continue
        usage, message_id = message.get("usage"), message.get("id")
        if not is_object(usage) or not isinstance(message_id, str) or message_id in events:
            continue
        if not message.get("stop_reason"):
            continue
        events[message_id] = usage_event(
            source, project, text(message.get("model")), upstream=message_id,
            provider_session=text(row.get("sessionId")),
            fresh=count(usage.get("input_tokens")),
            cache_read=count(usage.get("cache_read_input_tokens")),
            cache_write=count(usage.get("cache_creation_input_tokens")),
            output=count(usage.get("output_tokens")), at_ms=_epoch_ms(row.get("timestamp")),
        )
    return tuple(events.values())


def _codex(
    rows: list[dict[str, object]], cursor: UsageCursor, source: UsageSource, project: str,
) -> tuple[tuple[TokenUsageEvent, ...], UsageCursor]:
    events: list[TokenUsageEvent] = []
    model, ordinal, last_total = cursor.model, cursor.ordinal, cursor.last_total
    for row in rows:
        payload = row.get("payload")
        if not is_object(payload):
            continue
        if row.get("type") == "turn_context":
            model = text(payload.get("model")) or model
        elif row.get("type") == "event_msg" and payload.get("type") == "token_count":
            info = payload.get("info")
            if not is_object(info) or not is_object(last := info.get("last_token_usage")):
                continue
            raw_total = info.get("total_token_usage")
            total = ({key: value if isinstance(value, int) else None
                      for key, value in raw_total.items()} if is_object(raw_total) else None)
            if total == last_total:
                continue
            last_total, ordinal = total, ordinal + 1
            cached = count(last.get("cached_input_tokens"))
            events.append(usage_event(
                source, project, model, upstream=f"{source.provider_session_id}:{ordinal}",
                provider_session=source.provider_session_id,
                fresh=max(count(last.get("input_tokens")) - cached, 0), cache_read=cached,
                cache_write=count(last.get("cache_write_input_tokens")),
                output=count(last.get("output_tokens")), at_ms=_epoch_ms(row.get("timestamp")),
            ))
    return tuple(events), msgspec.structs.replace(
        cursor, model=model, ordinal=ordinal, last_total=last_total)


def _json(line: bytes) -> dict[str, object] | None:
    try:
        value: object = json.loads(line)  # pyright: ignore[reportAny]
    except ValueError:
        return None
    return value if is_object(value) else None


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _epoch_ms(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except ValueError:
        return None
