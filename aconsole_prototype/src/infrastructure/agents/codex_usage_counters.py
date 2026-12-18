"""Counters of Codex usage records: comparing totals and judging what one snapshot adds.

Without canonical records the series of totals decides what is new:

* the same total again is a repeat and adds nothing;
* a total that grew by exactly the last request is that request;
* a total that grew by more held requests that were not seen: the confirmed
  difference is added once, with an unknown number of requests;
* a total that went down started a new series: the last request is taken and
  the total is the new base.

Without a total, a ``last_token_usage`` is a new request when the log moved on
since the previous record or the usage differs from the previous one.
"""

from __future__ import annotations

from infrastructure.agents.usage_fact import is_object

type Counters = dict[str, int | None]

_FIELDS = ("input_tokens", "cached_input_tokens", "output_tokens")
_CANONICAL = "token_usage_record"


def same(total: Counters, other: Counters | None) -> bool:
    """Equal in every counter both have; the two kinds of totals may name more or fewer."""
    return other is not None and reaches(total, other) and reaches(other, total)


def reaches(total: Counters | None, other: object) -> bool:
    """Whether ``total`` is at least ``other`` in every counter both have."""
    if total is None or not is_object(other):
        return False
    shared = [key for key in other if key in total]
    return bool(shared) and all(
        (total[key] or 0) >= int_(other[key]) for key in shared)


def judge(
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
    grown_size = size(grown)
    if last is not None and grown_size <= size(last):
        return last, True
    if all(key in grown for key in _FIELDS):
        return {key: grown[key] for key in _FIELDS}, False
    return (last, False) if last is not None else None


def size(counters: Counters) -> int:
    if (whole := counters.get("total_tokens")) is not None:
        return whole
    return (counters.get("input_tokens") or 0) + (counters.get("output_tokens") or 0)


def counters(raw: dict[str, object]) -> Counters:
    return {key: value if isinstance(value, int) and not isinstance(value, bool) else None
            for key, value in raw.items()}


def int_(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def canonical(row: dict[str, object]) -> dict[str, object] | None:
    """The fields of a canonical record, whether it is a line or an event of its own."""
    payload = row.get("payload")
    if row.get("type") == _CANONICAL:
        return payload if is_object(payload) else row
    if row.get("type") == "event_msg" and is_object(payload) and payload.get("type") == _CANONICAL:
        return payload
    return None
