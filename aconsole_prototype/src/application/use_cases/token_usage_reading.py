"""Read the committed projection and tolerate mapping-shaped adapters.

The declared port returns DTOs. Older telemetry adapters expose the same
information as a mapping (``get_project_summary``) or use a synonym for the
lookup method, so this module normalizes those shapes before the use case
evaluates ``QuotaPolicy``. No adapter can change the committed totals here.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Mapping

from application.use_cases.token_usage_event import TokenUsageEvent
from application.use_cases.token_usage_protocol import TokenUsageTelemetry
from application.use_cases.usage_totals import UsageTotals

_SUMMARY_METHODS = (
    "usage_totals",
    "project_totals",
    "totals",
    "summary",
    "get_project_summary",
    "aggregate",
    "read_totals",
)
_FIND_METHODS = (
    "find_by_fingerprint",
    "get_by_fingerprint",
    "find",
    "load",
)


async def find_committed(
    telemetry: TokenUsageTelemetry,
    fingerprint: str,
) -> TokenUsageEvent | None:
    for name in _FIND_METHODS:
        method = getattr(telemetry, name, None)
        if callable(method):
            found = await maybe_await(method(fingerprint))
            return as_event(found)
    return None


async def committed_totals(
    telemetry: TokenUsageTelemetry,
    project_id: str,
) -> UsageTotals:
    for name in _SUMMARY_METHODS:
        method = getattr(telemetry, name, None)
        if callable(method):
            raw = await maybe_await(method(project_id))
            return as_totals(project_id, raw)
    raise TypeError("token usage telemetry does not expose a project aggregate")


async def maybe_await[T](value: T | Awaitable[T]) -> T:
    if inspect.isawaitable(value):
        return await value
    return value


def as_totals(project_id: str, raw: object) -> UsageTotals:
    if isinstance(raw, UsageTotals):
        return raw
    values = _values(raw)
    if values is None:
        raise TypeError("token usage aggregate must be UsageTotals or a mapping")
    cost = _optional_float(values.get("cost_usd_est", values.get("cost_usd")))
    return UsageTotals(
        project_id=_text(values.get("project_id")) or project_id,
        event_count=_number(values, "event_count", "rows", "count"),
        fresh_input_tokens=_number(values, "fresh_input_tokens", "fresh_input"),
        cache_read_tokens=_number(values, "cache_read_tokens", "cache_read"),
        cache_write_tokens=_number(values, "cache_write_tokens", "cache_write"),
        output_tokens=_number(values, "output_tokens", "output"),
        mcp_calls=_number(values, "mcp_calls"),
        mcp_bytes=_number(values, "mcp_bytes"),
        cost_usd_est=cost,
    )


def as_event(raw: object) -> TokenUsageEvent | None:
    if raw is None or isinstance(raw, TokenUsageEvent):
        return raw
    values = _values(raw)
    if values is None:
        raise TypeError("stored token usage event must be TokenUsageEvent or a mapping")
    fingerprint = values.get("fingerprint", values.get("event_fingerprint"))
    if not isinstance(fingerprint, str) or not fingerprint:
        return None
    return TokenUsageEvent(
        project_id=_text(values.get("project_id")),
        tab_id=_text(values.get("tab_id")),
        agent_kind=_text(values.get("agent_kind")),
        model_name=_text(values.get("model_name", values.get("model_id"))),
        source=_text(values.get("source")),
        upstream_event_id=_text(values.get("upstream_event_id")),
        work_session_id=_optional_text(values.get("work_session_id")),
        plan_id=_optional_text(values.get("plan_id")),
        plan_node_id=_optional_text(values.get("plan_node_id")),
        attempt_no=_optional_int(values.get("attempt_no")),
        fresh_input_tokens=_int(values.get("fresh_input_tokens")),
        cache_read_tokens=_int(values.get("cache_read_tokens")),
        cache_write_tokens=_int(values.get("cache_write_tokens")),
        output_tokens=_int(values.get("output_tokens")),
        mcp_calls=_int(values.get("mcp_calls")),
        mcp_bytes=_int(values.get("mcp_bytes")),
        cost_usd_est=_optional_float(values.get("cost_usd_est", values.get("cost_usd"))),
        recorded_at_epoch_ms=_optional_int(values.get("recorded_at_epoch_ms")),
        event_id=_optional_text(values.get("event_id")),
        fingerprint=fingerprint,
    )


def _values(raw: object) -> dict[str, object] | None:
    if not isinstance(raw, Mapping):
        return None
    values: dict[str, object] = {}
    for key, value in raw.items():  # pyright: ignore[reportUnknownVariableType]
        values[str(key)] = value  # pyright: ignore[reportUnknownArgumentType]
    return values


def _number(values: Mapping[str, object], *names: str) -> int:
    for name in names:
        found = _optional_int(values.get(name))
        if found is not None:
            return found
    return 0


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _optional_text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _int(value: object) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return 0


def _optional_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def _optional_float(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


__all__ = ["as_event", "as_totals", "committed_totals", "find_committed", "maybe_await"]
