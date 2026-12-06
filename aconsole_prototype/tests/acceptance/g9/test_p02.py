"""P02: keep exactly the newest 2 MiB of terminal history."""

from __future__ import annotations

from infrastructure.pty.terminal_ring_buffer import TerminalRingBuffer

_MIB = 1024 * 1024


def test_1_mib_then_2_mib_then_one_byte_keeps_only_the_new_tail() -> None:
    ring = TerminalRingBuffer()
    ring.write(b"A" * _MIB)
    ring.write(b"B" * (2 * _MIB))
    ring.write(b"C")

    snapshot = ring.snapshot()

    assert len(snapshot) == 2 * _MIB
    assert snapshot[: 2 * _MIB - 1] == b"B" * (2 * _MIB - 1)
    assert snapshot[-1:] == b"C"
    assert b"A" not in snapshot
    assert snapshot == b"B" * (2 * _MIB - 1) + b"C"


def test_chunked_writes_match_one_shot_and_oversized_chunk_keeps_its_tail() -> None:
    chunks = (b"a" * _MIB, b"b" * _MIB, b"c" * _MIB)
    chunked = TerminalRingBuffer()
    for chunk in chunks:
        chunked.write(chunk)

    one_shot = TerminalRingBuffer()
    one_shot.write(b"".join(chunks))
    assert chunked.snapshot() == one_shot.snapshot() == b"b" * _MIB + b"c" * _MIB

    oversized = TerminalRingBuffer()
    oversized.write(b"x" * (2 * _MIB + 7))
    assert oversized.snapshot() == b"x" * (2 * _MIB)
