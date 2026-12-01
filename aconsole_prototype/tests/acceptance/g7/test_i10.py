"""I10: pack context into 1600 B, 24 KiB, and 256 KiB UTF-8 budgets."""

from __future__ import annotations

import pytest

from application.context.token_budget_packer import (
    MAX_GRAPH_SLICE_BYTES,
    MAX_HANDOFF_BYTES,
    MAX_TOTAL_BYTES,
    ContextBudgetError,
    InvalidPackedContext,
    PackedContext,
    Section,
    TokenBudgetPacker,
    pack,
    section_wire_size,
)
from core.errors.error_code import ErrorCode

CYRILLIC = "ж"
EMOJI = "🙂"


def _bytes(text: str) -> bytes:
    return text.encode("utf-8")


def _assert_strict_wire(context: PackedContext) -> None:
    wire = context.wire
    assert isinstance(wire, bytes)
    text = wire.decode("utf-8")  # strict: no errors="ignore"
    assert isinstance(text, str)
    assert len(_bytes(text)) == len(wire)
    assert context.total_bytes == len(wire)
    assert context.total_bytes <= MAX_TOTAL_BYTES


def _exact_section(
    target_frame_bytes: int,
    *,
    mandatory: bool = False,
    kind: str = "dependency",
    section_id: str = "d",
    unit: str = CYRILLIC,
) -> Section:
    """Build a section whose complete framed size is exactly the target."""
    unit_bytes = len(_bytes(unit))
    count = max(0, (target_frame_bytes - 128) // unit_bytes)
    while (
        section_wire_size(Section(kind, section_id, unit * (count + 1), mandatory=mandatory))
        <= target_frame_bytes
    ):
        count += 1
    while count > 0 and (
        section_wire_size(Section(kind, section_id, unit * count, mandatory=mandatory))
        > target_frame_bytes
    ):
        count -= 1

    for extra in range(0, 8):
        candidate = Section(
            kind,
            section_id,
            unit * count + ("a" * extra),
            mandatory=mandatory,
        )
        if section_wire_size(candidate) == target_frame_bytes:
            return candidate
    raise AssertionError("could not hit the exact framed size")


def test_handoff_exact_boundary_is_kept_and_one_more_byte_is_cut_safely() -> None:
    exact = CYRILLIC * (MAX_HANDOFF_BYTES // len(_bytes(CYRILLIC)))
    exact_emoji = EMOJI * (MAX_HANDOFF_BYTES // len(_bytes(EMOJI)))
    assert len(_bytes(exact)) == MAX_HANDOFF_BYTES
    assert len(_bytes(exact_emoji)) == MAX_HANDOFF_BYTES

    kept = pack(exact, "slice", ())
    assert kept.handoff == exact
    assert kept.handoff_truncated is False
    _assert_strict_wire(kept)

    kept_emoji = pack(exact_emoji, "slice", ())
    assert kept_emoji.handoff == exact_emoji
    assert kept_emoji.handoff_truncated is False
    _assert_strict_wire(kept_emoji)

    # One more ASCII byte crosses 1600. The cut lands before that byte.
    over = pack(exact + "a", "slice", ())
    assert over.handoff == exact
    assert over.handoff_truncated is True
    assert len(_bytes(over.handoff)) == MAX_HANDOFF_BYTES
    _assert_strict_wire(over)

    # A two-byte Cyrillic character straddling the edge is removed whole.
    straddling = CYRILLIC * (MAX_HANDOFF_BYTES // len(_bytes(CYRILLIC))) + EMOJI
    cut = pack(straddling, "slice", ())
    assert cut.handoff == exact
    assert cut.handoff_truncated is True
    _assert_strict_wire(cut)


def test_graph_slice_exact_boundary_is_kept_and_one_more_byte_is_rejected() -> None:
    exact = CYRILLIC * (MAX_GRAPH_SLICE_BYTES // len(_bytes(CYRILLIC)))
    exact_emoji = EMOJI * (MAX_GRAPH_SLICE_BYTES // len(_bytes(EMOJI)))
    assert len(_bytes(exact)) == MAX_GRAPH_SLICE_BYTES
    assert len(_bytes(exact_emoji)) == MAX_GRAPH_SLICE_BYTES

    kept = pack("handoff", exact, ())
    assert kept.graph_slice == exact
    _assert_strict_wire(kept)

    kept_emoji = pack("handoff", exact_emoji, ())
    assert kept_emoji.graph_slice == exact_emoji
    _assert_strict_wire(kept_emoji)

    with pytest.raises(ContextBudgetError) as caught:
        _ = pack("handoff", exact + "a", ())

    assert caught.value.code == ErrorCode.RESPONSE_TOO_LARGE
    assert caught.value.details["section"] == "graph_slice"
    assert caught.value.details["limit"] == MAX_GRAPH_SLICE_BYTES
    assert caught.value.details["actual"] == MAX_GRAPH_SLICE_BYTES + 1


def test_package_exact_boundary_is_kept_and_one_more_byte_is_rejected() -> None:
    base = pack("handoff", "slice", ())
    target_frame = MAX_TOTAL_BYTES - base.total_bytes
    exact = _exact_section(target_frame, mandatory=True)

    packed = pack("handoff", "slice", (exact,))
    assert packed.total_bytes == MAX_TOTAL_BYTES
    _assert_strict_wire(packed)

    decoded = PackedContext.from_wire(packed.wire)
    assert decoded.total_bytes == MAX_TOTAL_BYTES
    assert decoded.sections[0].body == exact.body
    assert decoded.sections[0].mandatory is True

    over = Section(
        exact.kind,
        exact.id,
        exact.body + "a",
        mandatory=True,
    )
    with pytest.raises(ContextBudgetError) as caught:
        _ = pack("handoff", "slice", (over,))
    assert caught.value.code == ErrorCode.RESPONSE_TOO_LARGE
    assert caught.value.details["section"] == exact.id
    assert caught.value.details["limit"] == MAX_TOTAL_BYTES

    # The same one-byte overflow on an optional section is omitted, never
    # silently truncated and never allowed to push the wire over the cap.
    optional_over = Section(
        exact.kind,
        exact.id,
        exact.body + "a",
        mandatory=False,
    )
    omitted = pack("handoff", "slice", (optional_over,))
    assert omitted.total_bytes <= MAX_TOTAL_BYTES
    assert omitted.sections == ()
    assert omitted.omitted == (optional_over,)
    _assert_strict_wire(omitted)


def test_strict_wire_roundtrip_preserves_unicode_and_order() -> None:
    sections = (
        Section("dependency", "b", "сосед-B " + EMOJI, priority=1),
        Section("concept", "z", "понятие-Z", priority=0),
        Section("contract", "a", "контракт-A", priority=9, mandatory=True),
        Section("dependency", "a", "сосед-A", priority=1),
    )

    packed = pack("памятка " + EMOJI, "срез " + CYRILLIC, sections)

    assert [section.id for section in packed.sections] == ["a", "z", "a", "b"]
    assert [section.mandatory for section in packed.sections] == [
        True,
        False,
        False,
        False,
    ]
    _assert_strict_wire(packed)

    decoded = PackedContext.from_wire(packed.wire)
    assert decoded.handoff == packed.handoff
    assert decoded.graph_slice == packed.graph_slice
    assert decoded.sections == packed.sections
    assert decoded.total_bytes == packed.total_bytes

    # A body byte that is not valid UTF-8 must fail strict decoding.
    corrupted = bytearray(packed.wire)
    corrupted[-1] = 0xFF
    with pytest.raises(UnicodeDecodeError):
        _ = PackedContext.from_wire(corrupted)

    # A truncated frame is a typed wire error, never a repaired context.
    with pytest.raises(InvalidPackedContext):
        _ = PackedContext.from_wire(packed.wire[:-1])


def test_optional_sections_are_skipped_only_when_they_do_not_fit() -> None:
    small = Section("dependency", "small", "малый", priority=10)
    huge = Section("dependency", "huge", CYRILLIC * 200_000, priority=0)

    packed = pack("handoff", "slice", (small, huge))

    assert [section.id for section in packed.sections] == ["small"]
    assert packed.omitted == (huge,)
    _assert_strict_wire(packed)


def test_packer_facade_and_invalid_unicode_input_are_typed() -> None:
    packed = TokenBudgetPacker.pack("handoff", "slice", ())
    assert isinstance(packed, PackedContext)
    assert TokenBudgetPacker.MAX_FILE_SLICE_BYTES == MAX_GRAPH_SLICE_BYTES
    assert TokenBudgetPacker.MAX_TOTAL_BYTES == MAX_TOTAL_BYTES

    with pytest.raises(ContextBudgetError) as caught:
        _ = pack("\ud800", "slice", ())
    assert caught.value.code == ErrorCode.INVALID_PARAMS
    assert caught.value.details["reason"] == "invalid_utf8"
