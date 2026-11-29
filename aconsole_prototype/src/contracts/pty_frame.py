from dataclasses import dataclass
from enum import IntEnum
from uuid import UUID

HEADER_BYTES = 17
MAX_PAYLOAD_BYTES = 32 * 1024


class _PtyFrameKind(IntEnum):
    OUTPUT = 0x01
    INPUT = 0x02


PtyFrameKind = _PtyFrameKind


@dataclass(frozen=True, slots=True)
class PtyFrame:
    kind: PtyFrameKind
    pty_id: UUID
    payload: bytes


def encode_pty_frame(frame: PtyFrame) -> bytes:
    if len(frame.payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("PTY payload too large")
    return bytes((frame.kind,)) + frame.pty_id.bytes + frame.payload


def decode_pty_frame(raw: bytes, *, expected: PtyFrameKind) -> PtyFrame:
    if not HEADER_BYTES <= len(raw) <= HEADER_BYTES + MAX_PAYLOAD_BYTES:
        raise ValueError("invalid PTY frame length")
    if raw[0] != int(expected):
        raise ValueError("unexpected PTY frame kind")
    return PtyFrame(expected, UUID(bytes=raw[1:HEADER_BYTES]), raw[HEADER_BYTES:])
