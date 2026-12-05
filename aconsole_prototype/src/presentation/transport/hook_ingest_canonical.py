"""Canonical JSON used by hook digests and action summaries.

Object keys are sorted and separators are fixed, so two equivalent payload
spellings produce one digest. Non-finite floats are refused instead of being
turned into non-standard ``NaN`` JSON.
"""

from __future__ import annotations

import json


def canonical_json(value: object) -> str:
    """Return deterministic UTF-8 JSON text for a decoded JSON value."""
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


__all__ = ["canonical_json"]
