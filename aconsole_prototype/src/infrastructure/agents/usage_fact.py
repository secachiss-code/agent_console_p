"""One usage fact of a provider log or API and the plain values read from it."""

from __future__ import annotations

from datetime import datetime
from typing import TypeGuard

from application.use_cases.token_usage_event import TokenUsageEvent
from infrastructure.agents.usage_log_dto import UsageSource


def usage_event(
    source: UsageSource, project: str, model: str, *, upstream: str, provider_session: str,
    fresh: int, cache_read: int, cache_write: int, output: int, at_ms: int | None,
    request_key: str | None = None, exact: bool = True, cost_usd: float | None = None,
) -> TokenUsageEvent:
    return TokenUsageEvent(
        project_id=project, tab_id=source.session_id, work_session_id=source.session_id,
        agent_kind=source.kind.value, model_name=model or "unknown", source="usage_log",
        upstream_event_id=upstream, provider_session_id=provider_session or None,
        fresh_input_tokens=fresh, cache_read_tokens=cache_read, cache_write_tokens=cache_write,
        output_tokens=output, recorded_at_epoch_ms=at_ms,
        provider_request_key=request_key, requests_known=exact, cost_usd_est=cost_usd,
    )


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def text(value: object) -> str:
    return value if isinstance(value, str) else ""


def epoch_ms(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp() * 1000)
    except ValueError:
        return None
