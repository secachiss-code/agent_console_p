"""Extract an approval-bearing event from a decoded hook body."""

from __future__ import annotations

import hashlib

from presentation.transport.hook_ingest_canonical import canonical_json
from presentation.transport.hook_ingest_dto import HookApproval
from presentation.transport.hook_ingest_values import (
    first,
    first_bool,
    first_text,
    invalid,
    strings,
)

_APPROVAL_EVENTS = frozenset(
    (
        "permissionrequest",
        "permission.requested",
        "permission.asked",
        "approval.requested",
        "approval_request",
    ),
)
_ACTION_KEYS = ("tool_input", "input", "arguments", "command")


def approval_from(
    root: dict[str, object],
    *,
    provider_event_id: str,
    event_type: str,
) -> HookApproval | None:
    """Build the approval fact only for approval-bearing event names."""
    normalized = event_type.replace("_", "").lower()
    if normalized not in _APPROVAL_EVENTS and event_type.lower() not in _APPROVAL_EVENTS:
        return None
    action: object = {}
    for key in _ACTION_KEYS:
        if key in root:
            action = root[key]
            break
    tool_name = first_text(root, ("tool_name", "tool", "permission", "name")) or "unknown"
    try:
        action_text = canonical_json(action)
        digest = hashlib.sha256(
            canonical_json({"tool_name": tool_name, "input": action}).encode("utf-8"),
        ).hexdigest()
    except TypeError, ValueError:
        invalid("Hook approval action is not valid JSON", "tool_input")
    return HookApproval(
        approval_id=(
            first_text(root, ("approval_id", "request_id", "requestID", "id")) or provider_event_id
        ),
        tool_name=tool_name,
        command_summary=action_text[:512],
        input_sha256=digest,
        risk_tags=strings(first(root, ("risk_tags",))),
        native_only=first_bool(root, ("native_only",)),
    )


__all__ = ["approval_from"]
