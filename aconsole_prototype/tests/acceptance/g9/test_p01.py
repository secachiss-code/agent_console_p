from uuid import UUID

import pytest

from contracts.pty_frame import PtyFrame, PtyFrameKind, decode_pty_frame, encode_pty_frame


def test_pty_frame_keeps_uuid_byte_order_and_raw_payload() -> None:
    frame = PtyFrame(PtyFrameKind.OUTPUT, UUID("00112233-4455-6677-8899-aabbccddeeff"), b"\x1b\xff")
    wire = encode_pty_frame(frame)
    assert wire == bytes.fromhex("0100112233445566778899aabbccddeeff1bff")
    assert decode_pty_frame(wire, expected=PtyFrameKind.OUTPUT) == frame
    with pytest.raises(ValueError):
        _ = decode_pty_frame(wire, expected=PtyFrameKind.INPUT)
