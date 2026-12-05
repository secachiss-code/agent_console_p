"""Typed event and receipt values returned by the hook-ingest writer.

``DecodedHookEvent`` is handed to the writer after T03 and body validation.
Its durable key is ``(tab_id, provider_event_id)`` and its digest covers the
canonical body: a replay with the same digest belongs to the first receipt,
while another body under the same key is a conflict. ``HookReceipt`` is the
committed answer for that key.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass

from application.use_cases.token_usage_event import TokenUsageEvent
from application.use_cases.usage_result import UsageResult
from contracts.stream_dto import StreamItem


@dataclass(frozen=True, slots=True)
class HookApproval:
    """One approval-bearing hook after binding it to the authenticated tab."""

    approval_id: str
    tool_name: str
    command_summary: str
    input_sha256: str
    risk_tags: tuple[str, ...] = ()
    native_only: bool = False


@dataclass(frozen=True, slots=True)
class DecodedHookEvent:
    """A bounded hook body decoded and bound to one trusted tab."""

    project_id: str
    tab_id: str
    provider: str
    event_type: str
    provider_event_id: str
    digest: str
    body_json: str
    payload: Mapping[str, object]
    stream_item: StreamItem
    usage: TokenUsageEvent | None = None
    approval: HookApproval | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.tab_id, self.provider_event_id)

    @property
    def stable_event_id(self) -> str:
        return self.provider_event_id

    @property
    def kind(self) -> str:
        return self.event_type

    @property
    def message_id(self) -> str | None:
        return None if self.approval is None else self.approval.approval_id


@dataclass(frozen=True, slots=True)
class HookReceipt:
    """The committed result for one durable ``(tab_id, event id)`` key."""

    project_id: str
    tab_id: str
    provider_event_id: str
    digest: str
    event_id: str | None = None
    stream_item: StreamItem | None = None
    usage: UsageResult | None = None
    approval_id: str | None = None
    replayed: bool = False

    @property
    def key(self) -> tuple[str, str]:
        return (self.tab_id, self.provider_event_id)

    @property
    def duplicate(self) -> bool:
        return self.replayed

    @property
    def inserted(self) -> bool:
        return not self.replayed

    @property
    def accepted(self) -> bool:
        return True

    @property
    def stream(self) -> StreamItem | None:
        return self.stream_item

    @property
    def message_id(self) -> str | None:
        return self.event_id

    @classmethod
    def from_event(
        cls,
        event: DecodedHookEvent,
        *,
        event_id: str | None = None,
        usage: UsageResult | None = None,
        replayed: bool = False,
    ) -> HookReceipt:
        approval_id = None if event.approval is None else event.approval.approval_id
        return cls(
            project_id=event.project_id,
            tab_id=event.tab_id,
            provider_event_id=event.provider_event_id,
            digest=event.digest,
            event_id=event_id,
            stream_item=event.stream_item,
            usage=usage,
            approval_id=approval_id,
            replayed=replayed,
        )


def digest_for(body_json: str) -> str:
    """Return the stable digest of one canonical hook body."""
    return hashlib.sha256(body_json.encode("utf-8")).hexdigest()


HookEvent = DecodedHookEvent
HookEventPayload = DecodedHookEvent

__all__ = [
    "DecodedHookEvent",
    "HookApproval",
    "HookEvent",
    "HookEventPayload",
    "HookReceipt",
    "digest_for",
]
