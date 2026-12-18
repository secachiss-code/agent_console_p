"""Freeze the deterministic prefix of a step prompt (I11).

A provider KV cache can only be reused when two turns start with exactly the
same bytes. The shaper therefore splits a step context into two parts:

* **stable** sections - direction L0, the module contract L1, pinned concepts,
  dependency skeletons, and other content that does not depend on the current
  attempt. They are sorted by ``(kind, id, body, priority, mandatory)`` and
  serialized once, so any input permutation produces the same prefix.
* **tail** sections - handoff, target file slice, time, lease, fence, and
  cursor. This part is expected to change between turns and is appended after
  the frozen prefix. The caller supplies its order, which lets the lease stay
  strictly last.

Both parts use the unambiguous length-prefixed frames from I10
(:func:`application.context.token_budget_packer.encode_sections`), preceded by
an explicit schema marker::

    b"ACONSOLE-PREFIX/1\\n" b"S" <header-size> b":" <json-header> b"\\n" <body> ...
    b"ACONSOLE-TAIL/1\\n"   b"S" <header-size> b":" <json-header> b"\\n" <body> ...

The JSON header carries the body byte count, so no body byte can be mistaken
for a frame boundary. :attr:`StabilizedPrompt.prefix_sha256` is SHA-256 over
the exact prefix bytes, so changing a time, lease, fence, or cursor value leaves
it untouched while editing a stable body (for example a pinned concept
revision) changes it.

Stable sections also have a level (:mod:`prompt_cache_levels`) with its own
hash in :attr:`StabilizedPrompt.levels`; ``layered=True`` orders the prefix by
level, so the project part survives a change of module.

The combined prefix and tail are checked against I10's 256 KiB package budget.
The per-section I10 wire measurement is cross-checked against the bytes that
were actually encoded, so the reported size can never drift from the wire.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import ClassVar

from application.context.prompt_cache_levels import LEVELS, level_hashes, level_of
from application.context.token_budget_packer import (
    MAX_TOTAL_BYTES,
    ContextBudgetError,
    Section,
    encode_sections,
    section_wire_size,
)
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

__all__ = [
    "PREFIX_MAGIC",
    "PREFIX_SCHEMA",
    "PromptCacheStabilizer",
    "StabilizedPrompt",
    "TAIL_MAGIC",
    "TAIL_SCHEMA",
    "LEVELS",
    "level_of",
    "stabilize",
]


PREFIX_SCHEMA = "ACONSOLE-PREFIX/1"
TAIL_SCHEMA = "ACONSOLE-TAIL/1"
PREFIX_MAGIC = PREFIX_SCHEMA.encode("ascii") + b"\n"
TAIL_MAGIC = TAIL_SCHEMA.encode("ascii") + b"\n"


@dataclass(frozen=True, slots=True)
class StabilizedPrompt:
    """A prompt split into a byte-stable prefix and a dynamic tail.

    ``prefix`` and ``tail`` are the exact bytes that will be sent; both include
    their schema marker. ``stable`` is the canonical order actually encoded,
    and ``tail_sections`` preserves the caller's order.
    """

    prefix: bytes
    tail: bytes
    prefix_sha256: str
    stable: tuple[Section, ...]
    tail_sections: tuple[Section, ...]
    levels: tuple[tuple[str, str], ...] = ()
    """``(level, sha256)`` of the levels that hold stable sections, least changed first."""

    @property
    def prefix_bytes(self) -> bytes:
        """Alias for :attr:`prefix`."""
        return self.prefix

    @property
    def prefix_text(self) -> str:
        """Decode the frozen prefix as strict UTF-8."""
        return self.prefix.decode("utf-8")

    @property
    def tail_text(self) -> str:
        """Decode the dynamic tail as strict UTF-8."""
        return self.tail.decode("utf-8")

    @property
    def full_prompt(self) -> bytes:
        """Return the exact bytes of the whole prompt."""
        return self.prefix + self.tail

    @property
    def full_prompt_text(self) -> str:
        """Decode the whole prompt as strict UTF-8."""
        return self.full_prompt.decode("utf-8")

    @property
    def digest(self) -> str:
        """Alias for :attr:`prefix_sha256`."""
        return self.prefix_sha256

    @property
    def prefix_size(self) -> int:
        """Return the frozen prefix size in bytes."""
        return len(self.prefix)

    @property
    def tail_size(self) -> int:
        """Return the dynamic tail size in bytes."""
        return len(self.tail)

    @property
    def total_bytes(self) -> int:
        """Return the exact combined size, including both schema markers."""
        return len(self.prefix) + len(self.tail)

    def __len__(self) -> int:
        return self.total_bytes


def stabilize(
    stable: tuple[Section, ...],
    tail: tuple[Section, ...],
    *,
    layered: bool = False,
) -> StabilizedPrompt:
    """Serialize ``stable`` once and append ``tail`` after it.

    Stable sections are sorted, framed with I10's length-prefixed encoding, and
    hashed as exact UTF-8 bytes. Tail sections keep their supplied order, so
    time, lease, fence, and cursor sections remain at the end. The combined
    wire is required to fit I10's :data:`MAX_TOTAL_BYTES`; an over-budget
    prompt raises :class:`ContextBudgetError` instead of being truncated.
    """
    stable_sections = tuple(stable)
    tail_sections = tuple(tail)

    ordered_stable = tuple(sorted(stable_sections, key=_stable_sort_key))
    if layered:
        ordered_stable = tuple(sorted(
            ordered_stable, key=lambda section: LEVELS.index(level_of(section))))
    stable_frames = _measured_frames(ordered_stable)
    tail_frames = _measured_frames(tail_sections)

    prefix = PREFIX_MAGIC + stable_frames
    tail_wire = TAIL_MAGIC + tail_frames
    total = len(prefix) + len(tail_wire)
    if total > MAX_TOTAL_BYTES:
        raise _over_budget(total)

    return StabilizedPrompt(
        prefix=prefix,
        tail=tail_wire,
        prefix_sha256=hashlib.sha256(prefix).hexdigest(),
        stable=ordered_stable,
        tail_sections=tail_sections,
        levels=level_hashes(ordered_stable),
    )


class PromptCacheStabilizer:
    """Class facade for callers that keep the stabilizer as a service."""

    PREFIX_SCHEMA: ClassVar[str] = PREFIX_SCHEMA
    TAIL_SCHEMA: ClassVar[str] = TAIL_SCHEMA
    MAX_TOTAL_BYTES: ClassVar[int] = MAX_TOTAL_BYTES

    @classmethod
    def stabilize(
        cls,
        stable: tuple[Section, ...],
        tail: tuple[Section, ...],
        *,
        layered: bool = False,
    ) -> StabilizedPrompt:
        """Freeze one prompt; see :func:`stabilize`."""
        return stabilize(stable, tail, layered=layered)


def _stable_sort_key(section: Section) -> tuple[str, str, str, int, bool]:
    # ``kind``/``id`` are the card's required order. Body and the remaining
    # fields only break ties, which keeps duplicate kind/id sections
    # deterministic without making the order depend on the input sequence.
    return (
        section.kind,
        section.id,
        section.body,
        section.priority,
        section.mandatory,
    )


def _measured_frames(sections: tuple[Section, ...]) -> bytes:
    frames = encode_sections(sections)
    measured = sum(section_wire_size(section) for section in sections)
    if measured != len(frames):
        # Both sides come from I10; this guards against a future divergence
        # between its size accounting and its encoder.
        raise RuntimeError(
            "I10 section size accounting disagrees with its wire encoding"
        )
    return frames


def _over_budget(actual: int) -> ContextBudgetError:
    return ContextBudgetError(
        code=ErrorCode.RESPONSE_TOO_LARGE,
        category=ErrorCategory.VALIDATION,
        message=(
            f"stabilized prompt needs {actual} bytes, but the limit is "
            f"{MAX_TOTAL_BYTES}"
        ),
        hint="Remove or shorten stable sections, or drop optional tail content.",
        details={
            "section": "prompt",
            "limit": MAX_TOTAL_BYTES,
            "actual": actual,
        },
    )
