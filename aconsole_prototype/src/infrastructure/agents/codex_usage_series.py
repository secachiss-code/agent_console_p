"""Codex ``token_count`` records as usage facts, each added once.

A record carries ``last_token_usage`` (one request) and, usually, the
cumulative ``total_token_usage`` of the rollout. Codex has no id for a record,
so its key is the rollout id, the generation of the log and the byte offset
where its line starts. The series of totals decides what is new:

* the same total again is a repeat and adds nothing;
* a total that grew by exactly the last request is that request;
* a total that grew by more held requests that were not seen: the confirmed
  difference is added once, with an unknown number of requests;
* a total that went down started a new series: the last request is taken and
  the total is the new base.

Without a total, a ``last_token_usage`` is a new request when the log moved on
since the previous record or the usage differs from the previous one. Codex
``input_tokens`` includes cached input, so fresh input is the difference.
"""

from __future__ import annotations

import msgspec

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_fact import count, epoch_ms, is_object, text, usage_event
from infrastructure.agents.usage_log_dto import UsageCursor, UsageSource

type Counters = dict[str, int | None]

_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")


def codex_events(
    rows: list[tuple[int, dict[str, object]]], cursor: UsageCursor, source: UsageSource,
    project: str,
) -> tuple[tuple[TokenUsageEvent, ...], UsageCursor]:
    events: list[TokenUsageEvent] = []
    model, last_total, last_usage, active = (
        cursor.model, cursor.last_total, cursor.last_usage, cursor.active)
    for offset, row in rows:
        payload = row.get("payload")
        if not is_object(payload):
            continue
        if row.get("type") == "turn_context":
            model = text(payload.get("model")) or model
        if row.get("type") != "event_msg" or payload.get("type") != "token_count":
            active = True
            continue
        info = payload.get("info")
        if not is_object(info):
            continue
        raw_last, raw_total = info.get("last_token_usage"), info.get("total_token_usage")
        last = _counters(raw_last) if is_object(raw_last) else None
        total = _counters(raw_total) if is_object(raw_total) else None
        found = _judge(last, total, last_total, last_usage, active)
        if total is not None:
            last_total = total
        else:
            last_usage = last
        active = False
        if found is None:
            continue
        spent, exact = found
        cached = count(spent.get("cached_input_tokens"))
        events.append(usage_event(
            source, project, model, provider_session=source.provider_session_id,
            upstream=(key := f"{source.provider_session_id}:{cursor.generation}:{offset}"),
            request_key=key, exact=exact,
            fresh=max(count(spent.get("input_tokens")) - cached, 0), cache_read=cached,
            cache_write=count(spent.get("cache_write_input_tokens")),
            output=count(spent.get("output_tokens")), at_ms=epoch_ms(row.get("timestamp")),
        ))
    return tuple(events), msgspec.structs.replace(
        cursor, model=model, last_total=last_total, last_usage=last_usage, active=active)


def _judge(
    last: Counters | None, total: Counters | None, before: Counters | None,
    previous_last: Counters | None, active: bool,
) -> tuple[Counters, bool] | None:
    """What one record adds: the counters and whether they are exactly one request."""
    if total is None:
        if last is None or not any(last.values()):
            return None
        return (last, True) if active or last != previous_last else None
    if total == before:
        return None
    if before is None:
        return (last, True) if last is not None else None
    shared = [key for key in total if key in before]
    change = {key: (total[key] or 0) - (before[key] or 0) for key in shared}
    grown: Counters = dict(change)
    if any(value < 0 for value in change.values()):
        return (last, True) if last is not None else None
    if not any(grown.values()):
        return None
    size = _size(grown)
    if last is not None and size <= _size(last):
        return last, True
    if all(key in grown for key in _FIELDS):
        return {key: grown[key] for key in _FIELDS}, False
    return (last, False) if last is not None else None


def _size(counters: Counters) -> int:
    if (whole := counters.get("total_tokens")) is not None:
        return whole
    return (counters.get("input_tokens") or 0) + (counters.get("output_tokens") or 0)


def _counters(raw: dict[str, object]) -> Counters:
    return {key: value if isinstance(value, int) and not isinstance(value, bool) else None
            for key, value in raw.items()}
