"""The provider usage fact accepted by the D16 use case.

The provider event id (or a source cursor) identifies the fact. The fingerprint
binds it to the provider, the local project and tab, and the provider session.
Aliases mirror the decoded hook fixture so callers can pass ``provider``,
``session_id``, ``source_event_id``, and ``input_tokens`` directly.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TokenUsageEvent:
    """One decoded provider usage fact before a local row id is assigned."""

    project_id: str
    tab_id: str
    agent_kind: str
    model_name: str
    source: str
    upstream_event_id: str = ""
    work_session_id: str | None = None
    plan_id: str | None = None
    plan_node_id: str | None = None
    attempt_no: int | None = None
    fresh_input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    mcp_calls: int = 0
    mcp_bytes: int = 0
    cost_usd_est: float | None = None
    recorded_at_epoch_ms: int | None = None
    event_id: str | None = None
    fingerprint: str = ""
    provider_id: str | None = None
    provider_session_id: str | None = None
    source_event_id: str | None = None
    turn_or_msg_key: str | None = None
    provider_event_id: str | None = None
    source_cursor: str | None = None
    window_kind: str = "5h"
    resets_at_epoch_s: float | None = None
    is_leaf_l2_task: bool = False
    provider: str | None = None
    session_id: str | None = None
    provider_session: str | None = None
    input_tokens: int | None = None
    provider_request_key: str | None = None
    """The provider's own name of one request in the project and agent (logs and APIs only).

    It is not part of the fingerprint: the work session is attribution, not identity."""
    requests_known: bool | None = None
    """``True``: exactly one request. ``False``: confirmed tokens of an unknown number."""

    def __post_init__(self) -> None:
        provider = self.provider_id or self.provider or self.agent_kind
        session = (
            self.provider_session_id
            or self.provider_session
            or self.session_id
            or self.work_session_id
        )
        object.__setattr__(self, "provider", provider)
        if not self.provider_id:
            object.__setattr__(self, "provider_id", provider)
        object.__setattr__(self, "session_id", session)

        fresh = self.fresh_input_tokens
        if self.input_tokens is not None and fresh == 0:
            fresh = self.input_tokens
        object.__setattr__(self, "fresh_input_tokens", fresh)
        object.__setattr__(self, "input_tokens", fresh)
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", fingerprint_for(self))

    @property
    def stable_event_id(self) -> str:
        """The provider event id, or a source cursor when the provider has none."""
        candidates = (
            self.upstream_event_id,
            self.source_event_id,
            self.turn_or_msg_key,
            self.provider_event_id,
            self.source_cursor,
        )
        for candidate in candidates:
            if candidate:
                return candidate
        return ""


def fingerprint_for(event: TokenUsageEvent) -> str:
    """Hash provider, project/tab binding, provider session, and upstream key."""
    raw = "|".join(
        (
            event.provider or event.agent_kind,
            event.project_id,
            event.tab_id,
            event.session_id or "",
            event.stable_event_id,
        ),
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


__all__ = ["TokenUsageEvent", "fingerprint_for"]
