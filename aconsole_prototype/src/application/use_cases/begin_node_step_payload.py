"""Canonical open-step key for one H20 ``step_begin`` call."""

from __future__ import annotations

import hashlib

from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.enums.domain_enums import L2StepCursor

_DIGEST_VERSION = "node_step.begin.v1"


def open_step_digest(
    attempt_id: str,
    cursor: L2StepCursor | None,
    fence: int,
) -> str:
    """Hash ``(attempt, cursor, fence)`` as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "attempt_id": attempt_id,
        "cursor": None if cursor is None else cursor.value,
        "fence": fence,
        "version": _DIGEST_VERSION,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = ["open_step_digest"]
