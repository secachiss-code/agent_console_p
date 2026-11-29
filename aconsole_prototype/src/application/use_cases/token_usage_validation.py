"""Validation and duplicate-payload comparison for one usage fact.

The use case checks the project binding and counters before any I/O. A
committed fingerprint may only be replayed with the same persisted payload;
the local ``event_id``, receive time, and fingerprint itself are not payload.
"""

from __future__ import annotations

from application.use_cases.token_usage_event import TokenUsageEvent
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_COUNTERS = (
    "fresh_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "output_tokens",
    "mcp_calls",
    "mcp_bytes",
)


def validated(project_id: str, event: TokenUsageEvent) -> TokenUsageEvent:
    """Reject a foreign project or an impossible counter before the writer."""
    if not project_id:
        invalid("project_id must be a non-empty string", field="project_id")
    if event.project_id != project_id:
        raise AconsoleError(
            code=ErrorCode.SCOPE_VIOLATION,
            category=ErrorCategory.SECURITY,
            message="Token usage event belongs to another project",
            details={"project_id": project_id, "event_project_id": event.project_id},
        )
    for name, value in (
        ("fresh_input_tokens", event.fresh_input_tokens),
        ("cache_read_tokens", event.cache_read_tokens),
        ("cache_write_tokens", event.cache_write_tokens),
        ("output_tokens", event.output_tokens),
        ("mcp_calls", event.mcp_calls),
        ("mcp_bytes", event.mcp_bytes),
    ):
        if value < 0:
            invalid(
                f"Token usage counter '{name}' must be a non-negative integer",
                field=name,
            )
    if event.attempt_no is not None and event.attempt_no < 0:
        invalid("Token usage attempt_no must be a non-negative integer", field="attempt_no")
    if event.cost_usd_est is not None and event.cost_usd_est < 0:
        invalid("Token usage cost must not be negative", field="cost_usd_est")
    return event


def reject_conflict(incoming: TokenUsageEvent, existing: TokenUsageEvent) -> None:
    """Reject a replay whose persisted payload differs from the first row."""
    changed = tuple(
        name
        for name, old, new in (
            ("project_id", existing.project_id, incoming.project_id),
            ("work_session_id", existing.work_session_id, incoming.work_session_id),
            ("plan_id", existing.plan_id, incoming.plan_id),
            ("plan_node_id", existing.plan_node_id, incoming.plan_node_id),
            ("attempt_no", existing.attempt_no, incoming.attempt_no),
            ("tab_id", existing.tab_id, incoming.tab_id),
            ("agent_kind", existing.agent_kind, incoming.agent_kind),
            ("model_name", existing.model_name, incoming.model_name),
            ("source", existing.source, incoming.source),
            ("fresh_input_tokens", existing.fresh_input_tokens, incoming.fresh_input_tokens),
            ("cache_read_tokens", existing.cache_read_tokens, incoming.cache_read_tokens),
            ("cache_write_tokens", existing.cache_write_tokens, incoming.cache_write_tokens),
            ("output_tokens", existing.output_tokens, incoming.output_tokens),
            ("mcp_calls", existing.mcp_calls, incoming.mcp_calls),
            ("mcp_bytes", existing.mcp_bytes, incoming.mcp_bytes),
            ("cost_usd_est", existing.cost_usd_est, incoming.cost_usd_est),
        )
        if old != new
    )
    if not changed:
        return
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message="Token usage fingerprint already names a different payload",
        details={"fingerprint": incoming.fingerprint, "fields": changed},
    )


def invalid(message: str, *, field: str) -> None:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"field": field},
    )


__all__ = ["invalid", "reject_conflict", "validated"]
