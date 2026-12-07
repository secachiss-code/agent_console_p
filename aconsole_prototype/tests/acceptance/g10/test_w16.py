"""W16: reject PNG attachments outside the safe limits.

The fixtures build PNG bytes directly. Validation is metadata-only: the
validator may inflate IDAT to check its framing, but it never applies a pixel
filter and never imports an image decoder. A file is published to a temporary
directory only after :func:`validate_png` returns its metadata.
"""

from __future__ import annotations

import io
import struct
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import cast, final

import pytest

from infrastructure.attachments.png_validator import (
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_PIXELS,
    AttachmentPolicy,
    InvalidPngError,
    PngMeta,
    PngSource,
    validate_png,
)

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_IEND = b"IEND"


def _chunk(chunk_type: bytes, payload: bytes) -> bytes:
    body = chunk_type + payload
    return (
        struct.pack(">I", len(payload))
        + body
        + struct.pack(">I", zlib.crc32(body) & 0xFFFF_FFFF)
    )


def _raw_pixels(
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
) -> bytes:
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    row_bytes = (width * channels * bit_depth + 7) // 8
    return (b"\x00" + b"\x00" * row_bytes) * height


def _png(
    *,
    width: int = 1,
    height: int = 1,
    bit_depth: int = 8,
    color_type: int = 6,
    interlace: int = 0,
    raw: bytes | None = None,
    idat: bytes | None = None,
    ihdr: bytes | None = None,
) -> bytes:
    header = ihdr if ihdr is not None else struct.pack(
        ">IIBBBBB",
        width,
        height,
        bit_depth,
        color_type,
        0,
        0,
        interlace,
    )
    if idat is None:
        pixels = raw if raw is not None else _raw_pixels(
            width,
            height,
            bit_depth,
            color_type,
        )
        idat = zlib.compress(pixels)
    return (
        _SIGNATURE
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", idat)
        + _chunk(_IEND, b"")
    )


def _chunk_offsets(data: bytes, wanted: bytes) -> tuple[int, int, int]:
    position = len(_SIGNATURE)
    while position + 12 <= len(data):
        length = int.from_bytes(data[position : position + 4], "big")
        chunk_type = data[position + 4 : position + 8]
        data_start = position + 8
        crc_start = data_start + length
        if chunk_type == wanted:
            return position, data_start, crc_start
        position = crc_start + 4
    raise AssertionError(f"chunk {wanted!r} not found")


def _bad_crc(data: bytes, chunk_type: bytes = b"IDAT") -> bytes:
    _start, _data_start, crc_start = _chunk_offsets(data, chunk_type)
    changed = bytearray(data)
    changed[crc_start] ^= 0xFF
    return bytes(changed)


def _bad_chunk_length(data: bytes, chunk_type: bytes = b"IDAT") -> bytes:
    start, _data_start, _crc_start = _chunk_offsets(data, chunk_type)
    changed = bytearray(data)
    changed[start : start + 4] = (0x7FFF_FFFF).to_bytes(4, "big")
    return bytes(changed)


def _pad_to_size(data: bytes, total: int) -> bytes:
    """Insert one tEXt chunk before IEND so the whole file has ``total`` bytes."""
    iend = _chunk(_IEND, b"")
    assert data.endswith(iend)
    payload_size = total - len(data) - 12
    assert payload_size >= 2
    payload = b"k\x00" + b"x" * (payload_size - 2)
    return data[: -len(iend)] + _chunk(b"tEXt", payload) + iend


def _reason(error: InvalidPngError) -> object:
    return error.details.get("reason")


def test_valid_png_is_admitted_and_only_the_valid_file_passes() -> None:
    valid = _png()
    rejected_crc = _bad_crc(valid)
    oversized_header = _png(width=32_000_001, height=1, raw=b"")

    admitted: list[PngMeta] = []
    for candidate in (valid, rejected_crc, oversized_header):
        try:
            admitted.append(validate_png(candidate))
        except InvalidPngError:
            pass

    assert admitted == [PngMeta(width=1, height=1, size_bytes=len(valid))]
    assert admitted[0].pixels == 1
    assert admitted[0].content_type == "image/png"
    assert admitted[0].byte_size == len(valid)


def test_exact_byte_and_pixel_limits_are_inclusive() -> None:
    valid = _png()

    exact_bytes = _pad_to_size(valid, DEFAULT_MAX_BYTES)
    assert len(exact_bytes) == DEFAULT_MAX_BYTES
    assert validate_png(exact_bytes) == PngMeta(
        width=1,
        height=1,
        size_bytes=DEFAULT_MAX_BYTES,
    )

    over_bytes = _pad_to_size(valid, DEFAULT_MAX_BYTES + 1)
    with pytest.raises(InvalidPngError) as too_large:
        _ = validate_png(over_bytes)
    assert _reason(too_large.value) == "too_large"

    exact_pixels = AttachmentPolicy(max_bytes=len(valid), max_pixels=1)
    assert validate_png(valid, exact_pixels).pixels == 1

    two_pixels = _png(width=2, height=1)
    with pytest.raises(InvalidPngError) as pixel_limit:
        _ = validate_png(two_pixels, exact_pixels)
    assert _reason(pixel_limit.value) == "pixel_limit"
    assert DEFAULT_MAX_PIXELS == 32_000_000


_REJECTED_CASES: tuple[tuple[Callable[[bytes], bytes], str], ...] = (
    (lambda valid: b"X" + valid[1:], "bad_signature"),
    (lambda valid: valid[:-1], "truncated"),
    (lambda valid: valid[:16], "truncated"),
    (lambda valid: _bad_crc(valid), "bad_crc"),
    (lambda valid: _png(idat=b"not a zlib stream"), "bad_idat"),
    (lambda valid: valid[:-12], "truncated"),
    (lambda valid: valid + b"x", "trailing_data"),
    (lambda valid: _bad_chunk_length(valid), "too_large"),
    (
        lambda valid: _png(
            ihdr=struct.pack(">IIBBBBB", 1, 1, 8, 6, 1, 0, 0),
        ),
        "bad_ihdr",
    ),
    (lambda valid: _png(width=32_000_001, height=1, raw=b""), "pixel_limit"),
)


@pytest.mark.parametrize(("raw", "reason"), _REJECTED_CASES)
def test_malformed_inputs_are_rejected_without_publication(
    tmp_path: Path,
    raw: Callable[[bytes], bytes],
    reason: str,
) -> None:
    candidate = raw(_png())
    target_dir = tmp_path / reason
    target_dir.mkdir()
    target = target_dir / "attachment.png"

    with pytest.raises(InvalidPngError) as refused:
        meta = validate_png(candidate)
        _ = target.write_bytes(candidate)
        assert meta.size_bytes == len(candidate)

    assert _reason(refused.value) == reason
    assert not target.exists()
    assert list(target_dir.iterdir()) == []


def test_stream_input_is_read_in_bounded_chunks() -> None:
    valid = _png()

    @final
    class RecordingStream:
        def __init__(self, data: bytes) -> None:
            self._inner = io.BytesIO(data)
            self.read_sizes: list[int] = []

        def read(self, size: int = -1, /) -> bytes:
            self.read_sizes.append(size)
            return self._inner.read(size)

    stream = RecordingStream(valid)
    meta = validate_png(cast(PngSource, cast(object, stream)))
    assert meta.size_bytes == len(valid)
    assert max(stream.read_sizes) <= 64 * 1024
    assert len(stream.read_sizes) > 3


def test_fragmented_stream_is_admitted_and_truncation_is_refused() -> None:
    valid = _png()

    @final
    class FragmentedStream:
        def __init__(self, data: bytes) -> None:
            self._inner = io.BytesIO(data)

        def read(self, size: int = -1, /) -> bytes:
            return self._inner.read(min(size, 7))

    stream = cast(PngSource, cast(object, FragmentedStream(valid)))
    assert validate_png(stream).size_bytes == len(valid)

    with pytest.raises(InvalidPngError) as truncated:
        _ = validate_png(io.BytesIO(valid[:-1]))
    assert _reason(truncated.value) == "truncated"

    declared_huge = _bad_chunk_length(valid)
    with pytest.raises(InvalidPngError) as too_large:
        _ = validate_png(io.BytesIO(declared_huge))
    assert _reason(too_large.value) == "too_large"


def test_policy_aliases_and_invalid_policy_are_checked() -> None:
    valid = _png()
    policy = AttachmentPolicy(
        max_size_bytes=len(valid),
        max_pixels=1,
    )
    assert policy.max_bytes == len(valid)
    assert policy.max_size_bytes == len(valid)
    assert validate_png(valid, policy).pixels == 1

    with pytest.raises(InvalidPngError) as invalid:
        _ = validate_png(valid, AttachmentPolicy(max_bytes=0))
    assert _reason(invalid.value) == "invalid_policy"
