"""Turn Claude transcripts and Codex rollouts into D16 token usage facts.

Claude Code writes one JSONL line per content block of an assistant message;
every line of a finished message (``stop_reason`` set) repeats the final
``usage`` of that API request, so the message id in its provider session is
the provider request key. Codex writes ``event_msg/token_count`` records; the
rules for their counters live in ``codex_usage_series``. The rollout of a Codex
subagent also repeats the metadata of its parent, so the id comes from the
binding, not from the file.

Files are append-only as long as they stay the same: a read starts at the
confirmed byte offset, consumes only complete lines and returns the next
position, which the caller saves with the events. The position also keeps the
identity of the file and a digest of the bytes before it. A file that shrank,
or whose bytes before the position changed, was rotated or rewritten. A Claude
transcript whose every event carries its key is then read again from the start
(the keys drop what is known); otherwise the boundary of new usage is unknown,
the read skips to the end and the gap is kept in the position.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.cache_observation import CacheObservation
from infrastructure.agents.codex_quota_observation import observed_windows
from infrastructure.agents.codex_usage_series import codex_events
from infrastructure.agents.usage_fact import count, epoch_ms, is_object, text, usage_event
from infrastructure.agents.usage_log_dto import (
    UsageBatch,
    UsageCursor,
    UsageLogKind,
    UsageSource,
)
from infrastructure.agents.usage_source_error import UsageSourceError

_MAX_READ = 64 << 20
_TAIL = 4096
_BACK = 64 << 10


def read_log(
    source: UsageSource, path: Path, project_id: str, cursor: UsageCursor,
) -> UsageBatch:
    """Read the complete lines after ``cursor`` of the same, continued file."""
    try:
        with path.open("rb") as stream:
            cursor = _resume(stream, os.fstat(stream.fileno()), cursor, source)
            _ = stream.seek(cursor.offset)
            chunk = stream.read(_MAX_READ)
            end = chunk.rfind(b"\n") + 1
            offset = cursor.offset + end
            tail = _digest(stream, offset)
    except FileNotFoundError as error:
        raise UsageSourceError(f"The log {path} does not exist", missing=True) from error
    except OSError as error:
        raise UsageSourceError(f"Could not read {path}: {error.strerror}") from error
    rows = list(_rows(chunk[:end], cursor.offset))
    moved = msgspec.structs.replace(cursor, offset=offset, tail=tail)
    more = len(chunk) == _MAX_READ and end > 0
    if source.kind is UsageLogKind.CLAUDE_TRANSCRIPT:
        events, seen, flags = _claude([row for _, row in rows], source, project_id, moved.flags)
        moved = msgspec.structs.replace(moved, flags=flags)
        return UsageBatch(events, moved, more, observations=seen)
    events, moved, seen = codex_events(rows, moved, source, project_id)
    return UsageBatch(events, moved, more, quota=observed_windows(rows), observations=seen)


def _resume(
    stream: BinaryIO, info: os.stat_result, cursor: UsageCursor, source: UsageSource,
) -> UsageCursor:
    """The position to read from: the saved one, the start again, or the end after a gap."""
    device, inode = info.st_dev, info.st_ino
    if cursor.offset == 0:
        # Nothing was taken from this source yet: every event it gives will carry its key.
        return msgspec.structs.replace(cursor, keyed=True, device=device, inode=inode)
    same = cursor.inode == 0 or (cursor.device, cursor.inode) == (device, inode)
    if info.st_size < cursor.offset:
        reason = "truncated"
    elif cursor.tail and _digest(stream, cursor.offset) != cursor.tail:
        reason = "rewritten" if same else "replaced"
    else:
        return msgspec.structs.replace(cursor, device=device, inode=inode)
    generation = cursor.generation + 1
    if source.kind is UsageLogKind.CLAUDE_TRANSCRIPT and cursor.keyed:
        return UsageCursor(generation=generation, keyed=True, gap=cursor.gap, device=device,
                           inode=inode)
    boundary = _line_end(stream, info.st_size)
    when = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return UsageCursor(
        offset=boundary, generation=generation, model=cursor.model, device=device, inode=inode,
        gap=f"The log was {reason} ({when}); usage written before that moment is not counted",
    )


def _digest(stream: BinaryIO, offset: int) -> str:
    """A digest of at most 4 KiB before ``offset``: the history the position continues."""
    start = max(0, offset - _TAIL)
    _ = stream.seek(start)
    return hashlib.sha256(stream.read(offset - start)).hexdigest()[:32] if offset else ""


def _line_end(stream: BinaryIO, size: int) -> int:
    """The end of the last complete line of the file."""
    end = size
    while end > 0:
        start = max(0, end - _BACK)
        _ = stream.seek(start)
        found = stream.read(end - start).rfind(b"\n")
        if found >= 0:
            return start + found + 1
        end = start
    return 0


def _rows(chunk: bytes, base: int) -> list[tuple[int, dict[str, object]]]:
    """Every JSON object with the byte offset where its line starts in the file."""
    found: list[tuple[int, dict[str, object]]] = []
    position = 0
    for line in chunk.split(b"\n")[:-1]:
        row = _json(line)
        if row is not None:
            found.append((base + position, row))
        position += len(line) + 1
    return found


def _claude(
    rows: list[dict[str, object]], source: UsageSource, project: str, flags: tuple[str, ...],
) -> tuple[tuple[TokenUsageEvent, ...], tuple[CacheObservation, ...], tuple[str, ...]]:
    """Finished messages, their cache observations and the flags left for the next one."""
    events: dict[str, TokenUsageEvent] = {}
    seen: list[CacheObservation] = []
    waiting = list(flags)
    for row in rows:
        if row.get("type") == "system" and row.get("subtype") == "compact_boundary":
            waiting.append("compacted")
        message = row.get("message")
        if row.get("type") != "assistant" or not is_object(message):
            continue
        usage, message_id = message.get("usage"), message.get("id")
        if not is_object(usage) or not isinstance(message_id, str) or message_id in events:
            continue
        if not message.get("stop_reason"):
            continue
        # A resumed transcript copies the history with its first session id.
        session = text(row.get("sessionId")) or source.provider_session_id
        events[message_id] = usage_event(
            source, project, text(message.get("model")), upstream=message_id,
            provider_session=text(row.get("sessionId")),
            fresh=count(usage.get("input_tokens")),
            cache_read=count(usage.get("cache_read_input_tokens")),
            cache_write=count(usage.get("cache_creation_input_tokens")),
            output=count(usage.get("output_tokens")), at_ms=epoch_ms(row.get("timestamp")),
            request_key=f"{session}:{message_id}",
        )
        creation = usage.get("cache_creation")
        split = creation if is_object(creation) else {}
        seen.append(CacheObservation(
            request_key=f"{session}:{message_id}", metric_source="claude_transcript",
            flags=tuple(dict.fromkeys(waiting)),
            write_5m=_maybe(split.get("ephemeral_5m_input_tokens")),
            write_1h=_maybe(split.get("ephemeral_1h_input_tokens")),
            coverage=_coverage(usage, split)))
        waiting = []
    return tuple(events.values()), tuple(seen), tuple(dict.fromkeys(waiting))


def _maybe(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _coverage(usage: dict[str, object], split: dict[str, object]) -> str:
    """``inconsistent`` when the lifetimes of a cache write add up to more than the write."""
    parts = [_maybe(split.get(name)) for name in ("ephemeral_5m_input_tokens",
                                                   "ephemeral_1h_input_tokens")]
    known = [part for part in parts if part is not None]
    if known and sum(known) > count(usage.get("cache_creation_input_tokens")):
        return "inconsistent"
    return "complete"


def _json(line: bytes) -> dict[str, object] | None:
    try:
        value: object = json.loads(line)  # pyright: ignore[reportAny]
    except ValueError:
        return None
    return value if is_object(value) else None
