"""Canonical digest for one H05 L2 step request."""

from __future__ import annotations

import hashlib

from application.use_cases.submit_node_step_dto import StepSubmission
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue

_DIGEST_VERSION = "node_step.submit.v1"


def step_request_digest(submission: StepSubmission) -> str:
    """Hash the validated step payload as canonical JSON UTF-8."""
    payload: dict[str, JsonValue] = {
        "delta_sha256": submission.delta_sha256,
        "receipt_hash": submission.receipt_hash,
        "step": submission.step.value,
        "version": _DIGEST_VERSION,
    }
    encoded = JsonSerializer.dumps(payload).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = ["step_request_digest"]
