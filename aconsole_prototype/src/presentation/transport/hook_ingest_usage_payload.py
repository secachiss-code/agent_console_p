"""Extract one D16 token-usage fact from a decoded hook body.

Only values already bound to the authenticated project and tab enter the
event. Counter aliases mirror the recorded CLI fixtures. A malformed field
raises the typed ingest refusal before any writer call.
"""

from __future__ import annotations

from dataclasses import dataclass

from application.use_cases.token_usage_event import TokenUsageEvent
from presentation.transport.hook_ingest_values import (
    as_object,
    first,
    first_bool,
    first_int,
    first_text,
    integer,
    invalid,
    optional_float,
)

_USAGE_CONTAINERS = ("usage", "token_usage", "tokens", "token_usage_event")
_USAGE_KEYS = (
    "fresh_input_tokens",
    "input_tokens",
    "fresh_input",
    "cache_read_tokens",
    "cache_read",
    "cache_creation_input_tokens",
    "cache_write_tokens",
    "output_tokens",
    "output",
    "mcp_calls",
    "mcp_bytes",
    "cost_usd_est",
    "cost_usd",
)
_SOURCES = frozenset(("hook", "statusline", "usage_log", "step_submit", "mcp", "obscura"))
_SESSION_KEYS = (
    "provider_session_id",
    "session_id",
    "sessionId",
    "thread_id",
    "conversation_id",
)
_MODEL_KEYS = ("model_name", "model", "model_id")
_PROVIDER_KEYS = ("provider", "provider_id", "agent_kind", "agent")


@dataclass(frozen=True, slots=True)
class _Binding:
    project_id: str
    tab_id: str
    provider: str
    provider_event_id: str


def usage_from(
    root: dict[str, object],
    *,
    project_id: str,
    tab_id: str,
    provider: str,
    provider_event_id: str,
) -> TokenUsageEvent | None:
    """Build one D16 event when the body carries usage fields."""
    nested = _usage_container(root)
    if nested is None and not any(key in root for key in _USAGE_KEYS):
        return None
    base = root if nested is None else nested
    provider_name = first_text(base, _PROVIDER_KEYS) or first_text(root, _PROVIDER_KEYS) or provider
    if not provider_name:
        invalid("Hook usage payload does not name a provider", "provider")
    provider_session = first_text(base, _SESSION_KEYS) or first_text(root, _SESSION_KEYS) or None
    source = first_text(base, ("usage_source", "source")) or first_text(
        root,
        ("usage_source", "source"),
    )
    if source not in _SOURCES:
        source = "hook"
    cost = first(base, ("cost_usd_est", "cost_usd"))
    if cost is None:
        cost = first(root, ("cost_usd_est", "cost_usd"))
    binding = _Binding(project_id, tab_id, provider_name, provider_event_id)
    return TokenUsageEvent(
        project_id=binding.project_id,
        tab_id=binding.tab_id,
        agent_kind=binding.provider,
        model_name=first_text(base, _MODEL_KEYS) or first_text(root, _MODEL_KEYS) or "unknown",
        source=source,
        upstream_event_id=binding.provider_event_id,
        work_session_id=first_text(root, ("work_session_id", "local_session_id")) or None,
        plan_id=first_text(root, ("plan_id",)) or None,
        plan_node_id=first_text(root, ("plan_node_id", "node_id")) or None,
        attempt_no=first_int(root, ("attempt_no",)),
        fresh_input_tokens=_counter(
            base,
            root,
            ("fresh_input_tokens", "input_tokens", "fresh_input"),
        ),
        cache_read_tokens=_counter(base, root, ("cache_read_tokens", "cache_read")),
        cache_write_tokens=_counter(
            base,
            root,
            ("cache_write_tokens", "cache_creation_input_tokens", "cache_write"),
        ),
        output_tokens=_counter(base, root, ("output_tokens", "output")),
        mcp_calls=_counter(base, root, ("mcp_calls",)),
        mcp_bytes=_counter(base, root, ("mcp_bytes",)),
        cost_usd_est=optional_float(cost, "cost_usd_est"),
        recorded_at_epoch_ms=first_int(root, ("recorded_at_epoch_ms", "timestamp_ms")),
        provider_id=binding.provider,
        provider_session_id=provider_session,
        source_event_id=binding.provider_event_id,
        provider_event_id=binding.provider_event_id,
        window_kind=first_text(base, ("window_kind",)) or "5h",
        resets_at_epoch_s=optional_float(
            first(base, ("resets_at_epoch_s",)),
            "resets_at_epoch_s",
        ),
        is_leaf_l2_task=first_bool(root, ("is_leaf_l2_task", "leaf_l2")),
        session_id=provider_session,
    )


def _usage_container(root: dict[str, object]) -> dict[str, object] | None:
    for key in _USAGE_CONTAINERS:
        if key in root:
            return as_object(root[key], key)
    return None


def _counter(base: dict[str, object], root: dict[str, object], names: tuple[str, ...]) -> int:
    found = first(base, names)
    if found is None:
        found = first(root, names)
    if found is None:
        return 0
    value = integer(found, names[0])
    if value < 0:
        invalid(f"Hook counter '{names[0]}' must be non-negative", names[0])
    return value


__all__ = ["usage_from"]
