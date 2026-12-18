"""Codex usage records as usage facts, each request added once.

Newer Codex writes a canonical ``token_usage_record`` for every model
response: ``response_id``, the model, the usage of that request and the
cumulative ``thread_token_usage``. Its key is ``response:<response_id>``. Every
Codex also writes ``event_msg/token_count`` snapshots: ``last_token_usage``
(one request) and, usually, the cumulative ``total_token_usage`` of the
rollout. A snapshot has no id, so its key is the rollout id, the generation of
the log and the byte offset where its line starts. Once a rollout has given a
canonical record, records are the facts and snapshots only confirm them: a
snapshot whose total the records already reached adds nothing. One that went
further is held as *pending* until a record reaches its total; a second
uncovered snapshot adds the held one as its own request. A record whose total
equals one a snapshot already counted (snapshots came first) adds nothing.
The position keeps all of this between reads and restarts.

Otherwise ``codex_usage_counters.judge`` decides. Fresh input is ``input_tokens``
less cached input and cache writes; counters that cannot add up are kept and marked
``inconsistent``. Events that can change the cached prefix flag the next request.
"""

from __future__ import annotations

from typing import final

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.cache_observation import CacheObservation
from infrastructure.agents.codex_usage_counters import (
    Counters,
    canonical,
    counters,
    int_,
    judge,
    reaches,
    same,
)
from infrastructure.agents.usage_fact import count, epoch_ms, is_object, text, usage_event
from infrastructure.agents.usage_log_dto import UsageCursor, UsageSource

_ITEM_FLAGS = {"additional_tools": "tools_changed", "configuration_update": "config_changed"}


def codex_events(
    rows: list[tuple[int, dict[str, object]]], cursor: UsageCursor, source: UsageSource,
    project: str,
) -> tuple[tuple[TokenUsageEvent, ...], UsageCursor, tuple[CacheObservation, ...]]:
    series = _Series(cursor, source, project)
    for offset, row in rows:
        series.take(offset, row)
    return tuple(series.events), series.cursor(), tuple(series.observations)


@final
class _Series:
    def __init__(self, cursor: UsageCursor, source: UsageSource, project: str) -> None:
        self._start = cursor
        self._source = source
        self._project = project
        self.events: list[TokenUsageEvent] = []
        self.observations: list[CacheObservation] = []
        self._model = cursor.model
        self._last_total = cursor.last_total
        self._last_usage = cursor.last_usage
        self._active = cursor.active
        self._canonical = cursor.canonical
        self._pending = cursor.pending
        self._flags: list[str] = list(cursor.flags)
        self._effort = cursor.effort
        self._mode = cursor.mode
        self._seen_meta = cursor.offset > 0

    def cursor(self) -> UsageCursor:
        return msgspec.structs.replace(
            self._start, model=self._model, last_total=self._last_total,
            last_usage=self._last_usage, active=self._active, canonical=self._canonical,
            pending=self._pending, flags=tuple(dict.fromkeys(self._flags)), effort=self._effort,
            mode=self._mode)

    def take(self, offset: int, row: dict[str, object]) -> None:
        payload = row.get("payload")
        kind = row.get("type")
        if record := canonical(row):
            self._record(record, row)
            return
        if kind == "compacted":
            self._flags.append("compacted")
        if not is_object(payload):
            return
        if kind == "session_meta":
            if self._seen_meta:
                self._flags.append("resumed")
            self._seen_meta = True
        if kind == "turn_context":
            self._context(payload)
        if kind == "response_item" and (flag := _ITEM_FLAGS.get(text(payload.get("type")))):
            self._flags.append(flag)
        if kind != "event_msg" or payload.get("type") != "token_count":
            self._active = True
            return
        info = payload.get("info")
        if is_object(info):
            self._snapshot(offset, row, info)

    def _context(self, payload: dict[str, object]) -> None:
        self._model = text(payload.get("model")) or self._model
        effort = text(payload.get("effort")) or text(payload.get("reasoning_effort"))
        mode = payload.get("collaboration_mode")
        mode_text = text(mode.get("mode")) if is_object(mode) else text(mode)
        if effort and self._effort and effort != self._effort:
            self._flags.append("effort_changed")
        if mode_text and self._mode and mode_text != self._mode:
            self._flags.append("config_changed")
        self._effort = effort or self._effort
        self._mode = mode_text or self._mode

    def _record(self, record: dict[str, object], row: dict[str, object]) -> None:
        response = text(record.get("response_id"))
        raw = record.get("usage") or record.get("last_token_usage")
        if not response or not is_object(raw):
            return
        usage = counters(raw)
        raw_total = record.get("thread_token_usage") or record.get("total_token_usage")
        total = counters(raw_total) if is_object(raw_total) else None
        self._model = text(record.get("model")) or self._model
        was_canonical, self._canonical = self._canonical, True
        if total is not None and not was_canonical and same(total, self._last_total):
            # A snapshot before the first canonical record of the rollout already counted it.
            self._pending = None
            return
        if total is not None:
            self._last_total = total
            if self._pending is not None and reaches(total, self._pending.get("total")):
                self._pending = None
        session = (text(record.get("thread_id")) or text(record.get("session_id"))
                   or self._source.provider_session_id)
        self._add(usage, f"response:{response}", session, exact=True,
                  at=epoch_ms(row.get("timestamp")), source="codex_record")

    def _snapshot(self, offset: int, row: dict[str, object], info: dict[str, object]) -> None:
        raw_last, raw_total = info.get("last_token_usage"), info.get("total_token_usage")
        last = counters(raw_last) if is_object(raw_last) else None
        total = counters(raw_total) if is_object(raw_total) else None
        key = f"{self._source.provider_session_id}:{self._start.generation}:{offset}"
        at = epoch_ms(row.get("timestamp"))
        if self._canonical:
            self._confirm(key, last, total, at)
            return
        found = judge(last, total, self._last_total, self._last_usage, self._active)
        if total is not None:
            self._last_total = total
        else:
            self._last_usage = last
        self._active = False
        if found is not None:
            spent, exact = found
            self._add(spent, key, self._source.provider_session_id, exact=exact, at=at,
                      source="codex_snapshot")

    def _confirm(
        self, key: str, last: Counters | None, total: Counters | None, at: int | None,
    ) -> None:
        """A snapshot of a canonical rollout: a confirmation, or a request still uncovered."""
        self._active = False
        if total is None or last is None or reaches(self._last_total, total):
            return
        if self._pending is not None:
            held = self._pending
            self._pending = None
            usage = held.get("last")
            if is_object(usage):
                self._add(counters(usage), str(held.get("key")),
                          self._source.provider_session_id, exact=True,
                          at=int_(held.get("at")), source="codex_snapshot")
        self._pending = {"key": key, "last": dict(last), "total": dict(total), "at": at}
        self._last_total = total

    def _add(
        self, spent: Counters, key: str, session: str, *, exact: bool, at: int | None,
        source: str,
    ) -> None:
        cached = count(spent.get("cached_input_tokens"))
        write = count(spent.get("cache_write_input_tokens"))
        whole = count(spent.get("input_tokens"))
        coverage = "complete"
        if whole >= cached + write:
            fresh = whole - cached - write
        else:
            fresh = max(whole - cached, 0)
            coverage = "inconsistent"
        self.events.append(usage_event(
            self._source, self._project, self._model, provider_session=session, upstream=key,
            request_key=key, exact=exact, fresh=fresh, cache_read=cached, cache_write=write,
            output=count(spent.get("output_tokens")), at_ms=at,
        ))
        self.observations.append(CacheObservation(
            request_key=key, flags=tuple(dict.fromkeys(self._flags)), effort=self._effort,
            metric_source=source, coverage=coverage))
        self._flags = []
