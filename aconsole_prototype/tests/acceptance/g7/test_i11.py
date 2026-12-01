"""I11: a permuted stable context keeps one byte-identical cached prefix."""

from __future__ import annotations

import hashlib
import json
from typing import cast

import pytest

from application.context.prompt_cache_stabilizer import (
    PREFIX_MAGIC,
    PREFIX_SCHEMA,
    TAIL_MAGIC,
    TAIL_SCHEMA,
    PromptCacheStabilizer,
    StabilizedPrompt,
    stabilize,
)
from application.context.token_budget_packer import (
    MAX_TOTAL_BYTES,
    ContextBudgetError,
    Section,
    section_wire_size,
)
from core.errors.error_code import ErrorCode

CYRILLIC = "ж"
EMOJI = "🙂"


def _stable(revision: int = 7) -> tuple[Section, ...]:
    """The frozen part: direction, contract, a dependency, and a pinned concept.

    The bodies deliberately contain newlines and text that looks like an I10
    frame marker, so the test proves the length header, not luck, keeps the
    boundaries unambiguous.
    """
    return (
        Section(
            "direction",
            "L0",
            "Направление\nS999:{\"kind\":\"fake\"}\n" + CYRILLIC,
            priority=0,
            mandatory=True,
        ),
        Section("contract", "L1", "MODULE CONTRACT " + EMOJI, priority=1, mandatory=True),
        Section(
            "dependency",
            "src/app/domain.py",
            "def f(value: int) -> int",
            priority=5,
        ),
        Section(
            "concept",
            "pinned:concept:cache",
            f"revision={revision}; text=\"кэш префикса\"",
            priority=2,
        ),
    )


def _tail(
    *,
    lease_id: str = "lease-a",
    fence: int = 4,
    expires_at: int = 1_800_000_000,
    cursor: int = 10,
) -> tuple[Section, ...]:
    """The dynamic part. Time, lease, and cursor stay after the frozen prefix."""
    return (
        Section("handoff", "step-17", "handoff summary " + EMOJI, priority=3),
        Section(
            "file_slice",
            "src/app/domain.py",
            "def f(value: int) -> int:\n    ...",
            priority=4,
        ),
        Section("time", "clock", f"observed_at_epoch={expires_at}", priority=90),
        Section(
            "lease",
            "execution",
            f"lease_id={lease_id}\nfence={fence}\nexpires_at_epoch={expires_at}\ncursor={cursor}",
            priority=100,
        ),
    )


def _frames(blob: bytes, magic: bytes) -> tuple[tuple[str, str, int, bool, str], ...]:
    """Parse the length-prefixed frames independently of the implementation."""
    assert blob.startswith(magic)
    position = len(magic)
    frames: list[tuple[str, str, int, bool, str]] = []
    while position < len(blob):
        assert blob[position : position + 1] == b"S"
        colon = blob.index(b":", position + 1)
        header_size = int(blob[position + 1 : colon])
        header_start = colon + 1
        header_end = header_start + header_size
        header_text = blob[header_start:header_end].decode("utf-8")
        header = cast("dict[str, object]", json.loads(header_text))
        assert blob[header_end : header_end + 1] == b"\n"
        body_size = header["size"]
        assert isinstance(body_size, int)
        body_start = header_end + 1
        body_end = body_start + body_size
        body = blob[body_start:body_end].decode("utf-8")
        kind = header["kind"]
        section_id = header["id"]
        priority = header["priority"]
        mandatory = header["mandatory"]
        assert isinstance(kind, str)
        assert isinstance(section_id, str)
        assert isinstance(priority, int)
        assert isinstance(mandatory, bool)
        frames.append(
            (
                kind,
                section_id,
                priority,
                mandatory,
                body,
            )
        )
        position = body_end
    assert position == len(blob)
    return tuple(frames)


def test_permuted_stable_sections_and_a_different_lease_share_the_prefix() -> None:
    stable = _stable()

    first = stabilize(stable, _tail(lease_id="lease-a", fence=4, cursor=10))
    second = stabilize(
        tuple(reversed(stable)),
        _tail(lease_id="lease-b", fence=9, cursor=99, expires_at=1_800_000_500),
    )

    assert isinstance(first, StabilizedPrompt)
    assert first.prefix == second.prefix
    assert first.prefix_bytes == first.prefix
    assert first.prefix_sha256 == second.prefix_sha256
    assert first.digest == first.prefix_sha256
    assert first.prefix_sha256 == hashlib.sha256(first.prefix).hexdigest()

    assert first.tail != second.tail
    assert first.full_prompt != second.full_prompt
    assert first.prefix == first.full_prompt[: len(first.prefix)]

    # Both inputs canonicalize to the same explicit stable order.
    assert first.stable == second.stable
    assert [section.kind for section in first.stable] == [
        "concept",
        "contract",
        "dependency",
        "direction",
    ]


def test_changing_only_time_keeps_the_prefix_and_changes_the_tail() -> None:
    stable = _stable()

    early = stabilize(stable, _tail(expires_at=1_800_000_000))
    late = stabilize(stable, _tail(expires_at=1_900_000_000))

    assert early.prefix == late.prefix
    assert early.prefix_sha256 == late.prefix_sha256
    assert early.tail != late.tail
    assert b"1_800_000_000" in early.tail or b"1800000000" in early.tail
    assert b"1_900_000_000" in late.tail or b"1900000000" in late.tail


def test_changing_a_pinned_concept_revision_changes_the_digest() -> None:
    baseline = stabilize(_stable(revision=7), _tail())
    changed = stabilize(_stable(revision=8), _tail())

    assert baseline.stable != changed.stable
    assert baseline.prefix != changed.prefix
    assert baseline.prefix_sha256 != changed.prefix_sha256
    assert baseline.prefix_sha256 == hashlib.sha256(baseline.prefix).hexdigest()
    assert changed.prefix_sha256 == hashlib.sha256(changed.prefix).hexdigest()

    # The dynamic tail is untouched by a stable edit.
    assert baseline.tail == changed.tail


def test_prefix_has_schema_version_and_unambiguous_utf8_boundaries() -> None:
    stable = _stable()
    prompt = stabilize(stable, _tail())

    assert PREFIX_SCHEMA == "ACONSOLE-PREFIX/1"
    assert TAIL_SCHEMA == "ACONSOLE-TAIL/1"
    assert prompt.prefix.startswith(PREFIX_MAGIC)
    assert prompt.tail.startswith(TAIL_MAGIC)
    assert prompt.prefix_text.encode("utf-8") == prompt.prefix
    assert prompt.tail_text.encode("utf-8") == prompt.tail
    assert prompt.full_prompt_text.encode("utf-8") == prompt.full_prompt

    stable_frames = _frames(prompt.prefix, PREFIX_MAGIC)
    tail_frames = _frames(prompt.tail, TAIL_MAGIC)
    assert len(stable_frames) == len(stable)
    assert len(tail_frames) == len(_tail())
    assert [frame[0] for frame in stable_frames] == [
        "concept",
        "contract",
        "dependency",
        "direction",
    ]
    # A body that looks exactly like a frame marker is recovered whole.
    assert stable_frames[-1][4] == stable[0].body
    # The lease section remains strictly last in the tail.
    assert tail_frames[-1][0] == "lease"

    # The prefix size agrees with I10's per-section wire accounting.
    stable_bytes = len(prompt.prefix) - len(PREFIX_MAGIC)
    assert stable_bytes == sum(section_wire_size(section) for section in prompt.stable)
    tail_bytes = len(prompt.tail) - len(TAIL_MAGIC)
    assert tail_bytes == sum(section_wire_size(section) for section in prompt.tail_sections)
    assert prompt.total_bytes == len(prompt.prefix) + len(prompt.tail)
    assert prompt.total_bytes <= MAX_TOTAL_BYTES


def test_duplicate_kind_and_id_stay_deterministic() -> None:
    stable = (
        Section("concept", "same", "revision=2", priority=1),
        Section("concept", "same", "revision=1", priority=1),
        Section("contract", "L1", "contract", priority=0),
    )

    forward = stabilize(stable, _tail())
    backward = stabilize(tuple(reversed(stable)), _tail())

    assert forward.prefix == backward.prefix
    assert forward.prefix_sha256 == backward.prefix_sha256
    assert [section.body for section in forward.stable] == [
        "revision=1",
        "revision=2",
        "contract",
    ]


def test_a_prompt_over_the_i10_package_budget_is_refused() -> None:
    huge_stable = Section(
        "direction",
        "L0",
        "x" * MAX_TOTAL_BYTES,
        mandatory=True,
    )

    with pytest.raises(ContextBudgetError) as stable_over:
        _ = stabilize((huge_stable,), _tail())
    assert stable_over.value.code == ErrorCode.RESPONSE_TOO_LARGE
    assert stable_over.value.details["section"] == "prompt"
    assert stable_over.value.details["limit"] == MAX_TOTAL_BYTES

    with pytest.raises(ContextBudgetError) as tail_over:
        _ = stabilize(_stable(), (Section("tail", "huge", "y" * MAX_TOTAL_BYTES),))
    assert tail_over.value.code == ErrorCode.RESPONSE_TOO_LARGE
    actual = tail_over.value.details["actual"]
    assert isinstance(actual, int)
    assert actual > MAX_TOTAL_BYTES


def test_class_facade_exposes_the_same_contract() -> None:
    prompt = PromptCacheStabilizer.stabilize(_stable(), _tail())

    assert isinstance(prompt, StabilizedPrompt)
    assert PromptCacheStabilizer.PREFIX_SCHEMA == PREFIX_SCHEMA
    assert PromptCacheStabilizer.TAIL_SCHEMA == TAIL_SCHEMA
    assert PromptCacheStabilizer.MAX_TOTAL_BYTES == MAX_TOTAL_BYTES
    assert prompt.prefix_sha256 == hashlib.sha256(prompt.prefix).hexdigest()
