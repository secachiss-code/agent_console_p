"""Validate a PNG attachment before it is published.

The validator walks PNG chunks with bounded reads. It checks the signature,
the IHDR fields, every chunk CRC, the declared byte and pixel limits, and
inflates the IDAT stream only to prove that its zlib framing and decoded byte
count match IHDR. Pixel filters are never applied and no image library is
imported, so a valid file is admitted without materialising its pixels.

The public :func:`validate_png` accepts an in-memory blob or a binary stream.
A stream is consumed incrementally, which keeps the extra memory O(1); an
in-memory blob is read through a zero-copy memory view. Any malformed or
oversized input raises :class:`InvalidPngError` before a caller can save it.
"""

from __future__ import annotations

import zlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import BinaryIO, Final, NoReturn, Protocol, TypeGuard, cast, final

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

PNG_SIGNATURE: Final[bytes] = b"\x89PNG\r\n\x1a\n"
DEFAULT_MAX_BYTES: Final[int] = 8 * 1024**2
DEFAULT_MAX_PIXELS: Final[int] = 32_000_000

# PNG stores chunk lengths in a signed 31-bit field.
_MAX_CHUNK_LENGTH: Final[int] = 0x7FFF_FFFF
_IHDR_LENGTH: Final[int] = 13
_READ_CHUNK: Final[int] = 64 * 1024
_ADAM7: Final[tuple[tuple[int, int, int, int], ...]] = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)
_CHANNELS: Final[dict[int, int]] = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_BIT_DEPTHS: Final[dict[int, frozenset[int]]] = {
    0: frozenset({1, 2, 4, 8, 16}),
    2: frozenset({8, 16}),
    3: frozenset({1, 2, 4, 8}),
    4: frozenset({8, 16}),
    6: frozenset({8, 16}),
}
_CRITICAL_CHUNKS: Final[frozenset[bytes]] = frozenset(
    {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
)

type Blob = bytes | bytearray | memoryview
type PngSource = Blob | BinaryIO


class InvalidPngError(AconsoleError):
    """A typed refusal. The caller must not publish the attachment."""


def invalid_png(
    message: str,
    *,
    reason: str,
    **details: object,
) -> InvalidPngError:
    """Build the canonical refusal for a PNG validation failure."""
    return InvalidPngError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        hint="Attach a valid PNG within the byte and pixel limits",
        details={"kind": "invalid_png", "reason": reason, **details},
    )


@dataclass(frozen=True, slots=True, init=False)
class AttachmentPolicy:
    """Limits applied before an attachment receives an identifier.

    ``max_bytes`` includes the PNG signature and every chunk. ``max_pixels``
    is the product of the IHDR width and height. Both limits are inclusive.
    """

    max_bytes: int
    max_pixels: int

    def __init__(
        self,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_pixels: int = DEFAULT_MAX_PIXELS,
        *,
        max_size_bytes: int | None = None,
    ) -> None:
        object.__setattr__(
            self,
            "max_bytes",
            max_bytes if max_size_bytes is None else max_size_bytes,
        )
        object.__setattr__(self, "max_pixels", max_pixels)

    @property
    def max_size_bytes(self) -> int:
        """Alias used by callers that name the byte limit explicitly."""
        return self.max_bytes


DEFAULT_POLICY: Final[AttachmentPolicy] = AttachmentPolicy()


@dataclass(frozen=True, slots=True)
class PngMeta:
    """Metadata of a PNG that passed every check and may be published."""

    width: int
    height: int
    size_bytes: int

    @property
    def pixels(self) -> int:
        """The number of pixels declared by IHDR."""
        return self.width * self.height

    @property
    def byte_size(self) -> int:
        """Alias for ``size_bytes`` used by attachment receipts."""
        return self.size_bytes

    @property
    def content_type(self) -> str:
        """The only media type this validator admits."""
        return "image/png"


def validate_png(
    source: PngSource,
    policy: AttachmentPolicy | None = None,
) -> PngMeta:
    """Validate one PNG and return its metadata.

    ``policy`` defaults to the card limits: 8 MiB and 32 megapixels. The
    source is never decoded into pixels and is never modified.
    """
    max_bytes, max_pixels = _policy_limits(policy)
    if isinstance(source, bytes | bytearray | memoryview):
        view = _byte_view(source)
        size = view.nbytes
        if size == 0:
            _reject("empty", "PNG is empty")
        if size > max_bytes:
            _reject(
                "too_large",
                f"PNG is {size} bytes; the limit is {max_bytes}",
                size_bytes=size,
                max_bytes=max_bytes,
            )
        reader = _BoundedReader(_MemorySource(view), max_bytes)
    else:
        if not callable(getattr(source, "read", None)):
            _reject("invalid_source", "PNG source is not a binary stream")
        reader = _BoundedReader(source, max_bytes)
    return _PngValidator(reader, max_pixels).run()


async def validate_png_async(
    source: PngSource,
    policy: AttachmentPolicy | None = None,
) -> PngMeta:
    """Async adapter for callers that model the contract as a Promise."""
    return validate_png(source, policy)


async def validatePng(
    source: PngSource,
    policy: AttachmentPolicy | None = None,
) -> PngMeta:
    """Contract spelling for the asynchronous attachment boundary."""
    return validate_png(source, policy)


# A short alias for callers that treat the module as a namespace of validators.
validate = validate_png


@dataclass(frozen=True, slots=True)
class _Ihdr:
    width: int
    height: int
    bit_depth: int
    color_type: int
    compression: int
    filter_method: int
    interlace: int


@final
class _PngValidator:
    def __init__(self, reader: _BoundedReader, max_pixels: int) -> None:
        self._reader = reader
        self._max_pixels = max_pixels
        self._ihdr: _Ihdr | None = None
        self._decoder: _IdatDecoder | None = None
        self._seen_idat = False
        self._idat_closed = False
        self._seen_iend = False
        self._seen_plte = False

    def run(self) -> PngMeta:
        signature = self._reader.read_exact(8)
        if signature != PNG_SIGNATURE:
            _reject("bad_signature", "PNG signature is not valid")

        first = True
        while True:
            length, chunk_type = self._read_header()
            if first and chunk_type != b"IHDR":
                _reject("bad_ihdr", "IHDR must be the first PNG chunk")
            if chunk_type == b"IHDR":
                self._read_ihdr(length)
            elif chunk_type == b"IDAT":
                self._read_idat(length)
            elif chunk_type == b"PLTE":
                self._read_plte(length)
            elif chunk_type == b"IEND":
                self._read_iend(length)
                break
            else:
                self._read_ancillary(length, chunk_type)
            first = False

        self._finish()
        if self._ihdr is None:
            _reject("missing_ihdr", "PNG contains no IHDR")
        return PngMeta(
            width=self._ihdr.width,
            height=self._ihdr.height,
            size_bytes=self._reader.total,
        )

    def _read_header(self) -> tuple[int, bytes]:
        header = self._reader.read_exact(8)
        length = int.from_bytes(header[:4], "big")
        chunk_type = header[4:]
        _check_chunk_type(chunk_type)
        if length > _MAX_CHUNK_LENGTH:
            _reject("bad_chunk_length", "PNG chunk length exceeds the format limit")
        if length > self._reader.remaining:
            _reject(
                "too_large",
                "PNG chunk would exceed the attachment byte limit",
                chunk_type=_chunk_name(chunk_type),
                chunk_length=length,
            )
        return length, chunk_type

    def _read_ihdr(self, length: int) -> None:
        if self._ihdr is not None:
            _reject("bad_ihdr", "PNG contains more than one IHDR")
        if length != _IHDR_LENGTH:
            _reject("bad_ihdr", "IHDR length is not 13 bytes")
        payload = self._reader.read_exact(length)
        self._verify_crc(b"IHDR", payload)
        width = int.from_bytes(payload[0:4], "big")
        height = int.from_bytes(payload[4:8], "big")
        ihdr = _Ihdr(
            width=width,
            height=height,
            bit_depth=payload[8],
            color_type=payload[9],
            compression=payload[10],
            filter_method=payload[11],
            interlace=payload[12],
        )
        _validate_ihdr(ihdr)
        if width * height > self._max_pixels:
            _reject(
                "pixel_limit",
                f"PNG has {width * height} pixels; the limit is {self._max_pixels}",
                width=width,
                height=height,
                max_pixels=self._max_pixels,
            )
        self._ihdr = ihdr
        self._decoder = _IdatDecoder(_decoded_size(ihdr))

    def _read_plte(self, length: int) -> None:
        ihdr = self._require_ihdr("PLTE")
        if self._seen_plte:
            _reject("bad_plte", "PNG contains more than one PLTE")
        if self._seen_idat:
            _reject("bad_plte", "PLTE must appear before IDAT")
        if ihdr.color_type in (0, 4):
            _reject("bad_plte", "PLTE is forbidden for a grayscale image")
        if length == 0 or length % 3 != 0:
            _reject("bad_plte", "PLTE length is not a whole number of entries")
        entries = length // 3
        if entries > 256:
            _reject("bad_plte", "PLTE has more than 256 entries")
        if ihdr.color_type == 3 and entries > 1 << ihdr.bit_depth:
            _reject("bad_plte", "PLTE has more entries than the bit depth allows")
        payload = self._reader.read_exact(length)
        self._verify_crc(b"PLTE", payload)
        self._seen_plte = True

    def _read_idat(self, length: int) -> None:
        ihdr = self._require_ihdr("IDAT")
        if self._seen_idat and self._idat_closed:
            _reject("bad_idat", "IDAT chunks are not consecutive")
        if ihdr.color_type == 3 and not self._seen_plte:
            _reject("bad_plte", "An indexed image requires PLTE before IDAT")
        self._seen_idat = True
        decoder = self._decoder
        if decoder is None:
            _reject("bad_ihdr", "IDAT appears before IHDR")
        crc = self._reader.read_stream(length, decoder.feed, prefix=b"IDAT")
        self._verify_crc(b"IDAT", crc=crc)

    def _read_ancillary(self, length: int, chunk_type: bytes) -> None:
        if self._seen_idat:
            self._idat_closed = True
        crc = self._reader.read_stream(length, _ignore_block, prefix=chunk_type)
        self._verify_crc(chunk_type, crc=crc)

    def _read_iend(self, length: int) -> None:
        if length != 0:
            _reject("bad_iend", "IEND length is not zero")
        _ = self._require_ihdr("IEND")
        if not self._seen_idat:
            _reject("missing_idat", "PNG contains no IDAT chunk")
        self._verify_crc(b"IEND", b"")
        if self._seen_iend:
            _reject("bad_iend", "PNG contains more than one IEND")
        self._seen_iend = True
        if self._reader.has_more():
            if self._reader.total >= self._reader.limit:
                _reject(
                    "too_large",
                    "PNG has data after IEND and exceeds the byte limit",
                    max_bytes=self._reader.limit,
                )
            _reject("trailing_data", "PNG has data after IEND")

    def _verify_crc(
        self,
        chunk_type: bytes,
        payload: bytes = b"",
        *,
        crc: int | None = None,
    ) -> None:
        actual = crc if crc is not None else zlib.crc32(payload, zlib.crc32(chunk_type))
        stored = int.from_bytes(self._reader.read_exact(4), "big")
        if actual != stored:
            _reject(
                "bad_crc",
                f"PNG chunk {_chunk_name(chunk_type)} has an invalid CRC",
                chunk_type=_chunk_name(chunk_type),
                expected=f"{actual:08x}",
                stored=f"{stored:08x}",
            )

    def _require_ihdr(self, chunk_name: str) -> _Ihdr:
        if self._ihdr is None:
            _reject("bad_ihdr", f"{chunk_name} appears before IHDR")
        return self._ihdr

    def _finish(self) -> None:
        if self._ihdr is None:
            _reject("missing_ihdr", "PNG contains no IHDR")
        if not self._seen_idat:
            _reject("missing_idat", "PNG contains no IDAT chunk")
        if not self._seen_iend:
            _reject("missing_iend", "PNG contains no IEND")
        if self._ihdr.color_type == 3 and not self._seen_plte:
            _reject("bad_plte", "An indexed image requires PLTE")
        decoder = self._decoder
        if decoder is None:
            _reject("bad_ihdr", "IDAT decoder is unavailable")
        decoder.finish()


@final
class _IdatDecoder:
    """Inflate IDAT into a counter, never into a pixel buffer."""

    def __init__(self, expected: int) -> None:
        self._inflater = zlib.decompressobj()
        self._expected = expected
        self._produced = 0
        self._ended = False

    def feed(self, data: bytes) -> None:
        if not data:
            return
        if self._ended:
            _reject("bad_idat", "IDAT data follows the end of the zlib stream")
        pending = data
        while True:
            room = self._expected - self._produced + 1
            cap = min(_READ_CHUNK, room)
            try:
                block = self._inflater.decompress(pending, cap)
            except zlib.error as error:
                _reject("bad_idat", "IDAT is not a valid zlib stream", cause=error)
            self._count(block)
            if self._inflater.eof:
                if self._inflater.unused_data:
                    _reject("bad_idat", "IDAT has data after the zlib stream")
                self._ended = True
                return
            tail = self._inflater.unconsumed_tail
            if tail:
                if tail == pending:
                    _reject("bad_idat", "IDAT zlib stream made no progress")
                pending = tail
                continue
            if len(block) == cap:
                # The output cap, not the input, stopped this round.
                pending = b""
                continue
            return

    def finish(self) -> None:
        if not self._ended:
            while True:
                room = self._expected - self._produced + 1
                cap = min(_READ_CHUNK, room)
                try:
                    block = self._inflater.decompress(b"", cap)
                except zlib.error as error:
                    _reject("bad_idat", "IDAT zlib stream is truncated", cause=error)
                self._count(block)
                if self._inflater.eof:
                    self._ended = True
                    break
                if not block:
                    _reject("bad_idat", "IDAT zlib stream is truncated")
        if self._produced != self._expected:
            _reject(
                "bad_idat",
                "IDAT decoded size does not match IHDR",
                decoded_bytes=self._produced,
                expected_bytes=self._expected,
            )

    def _count(self, block: bytes) -> None:
        self._produced += len(block)
        if self._produced > self._expected:
            _reject(
                "bad_idat",
                "IDAT expands beyond the size declared by IHDR",
                decoded_bytes=self._produced,
                expected_bytes=self._expected,
            )


class _Readable(Protocol):
    def read(self, size: int, /) -> bytes: ...


@final
class _MemorySource:
    """Read a byte buffer without copying the whole blob."""

    def __init__(self, data: memoryview) -> None:
        self._data = data
        self._offset = 0

    def read(self, size: int, /) -> bytes:
        if size < 0 or self._offset + size > self._data.nbytes:
            end = self._data.nbytes
        else:
            end = self._offset + size
        piece = self._data[self._offset : end]
        self._offset = end
        return piece.tobytes()


@final
class _BoundedReader:
    """Exact and streaming reads that never exceed the attachment limit."""

    def __init__(self, source: _Readable, limit: int) -> None:
        self._source = source
        self.limit = limit
        self.total = 0

    @property
    def remaining(self) -> int:
        return self.limit - self.total

    def read_exact(self, size: int) -> bytes:
        if size < 0:
            _reject("invalid_source", "PNG reader requested a negative size")
        if size > self.remaining:
            _reject(
                "too_large",
                "PNG would exceed the attachment byte limit",
                max_bytes=self.limit,
            )
        data = self._read_into(size)
        if len(data) != size:
            _reject("truncated", "PNG ended before the expected bytes were read")
        self.total += size
        return data

    def read_stream(
        self,
        size: int,
        consume: Callable[[bytes], None],
        *,
        prefix: bytes = b"",
    ) -> int:
        if size < 0:
            _reject("bad_chunk_length", "PNG chunk length is negative")
        if size > self.remaining:
            _reject(
                "too_large",
                "PNG chunk would exceed the attachment byte limit",
                max_bytes=self.limit,
            )
        crc = zlib.crc32(prefix)
        left = size
        while left:
            piece = self._source.read(min(_READ_CHUNK, left))
            if not piece:
                _reject("truncated", "PNG ended inside a chunk")
            if len(piece) > left:
                _reject("invalid_source", "PNG source returned too many bytes")
            self.total += len(piece)
            left -= len(piece)
            crc = zlib.crc32(piece, crc)
            consume(piece)
        return crc

    def has_more(self) -> bool:
        piece = self._source.read(1)
        return bool(piece)

    def _read_into(self, size: int) -> bytes:
        pieces: list[bytes] = []
        left = size
        while left:
            piece = self._source.read(left)
            if not piece:
                break
            if len(piece) > left:
                _reject("invalid_source", "PNG source returned too many bytes")
            pieces.append(piece)
            left -= len(piece)
        return b"".join(pieces)


def _ignore_block(_block: bytes) -> None:
    """Streaming sink for chunks whose payload is only needed for its CRC."""


def _check_chunk_type(chunk_type: bytes) -> None:
    if len(chunk_type) != 4 or any(
        not (65 <= byte <= 90 or 97 <= byte <= 122) for byte in chunk_type
    ):
        _reject("bad_chunk_type", "PNG chunk type is not four ASCII letters")
    if not 65 <= chunk_type[2] <= 90:
        _reject("bad_chunk_type", "PNG chunk type has the reserved bit set")
    if chunk_type[:1].isupper() and chunk_type not in _CRITICAL_CHUNKS:
        _reject(
            "unknown_critical_chunk",
            f"PNG contains unknown critical chunk {_chunk_name(chunk_type)}",
            chunk_type=_chunk_name(chunk_type),
        )


def _chunk_name(chunk_type: bytes) -> str:
    return chunk_type.decode("ascii", errors="replace")


def _validate_ihdr(ihdr: _Ihdr) -> None:
    if ihdr.width == 0 or ihdr.height == 0:
        _reject("bad_ihdr", "IHDR width and height must be positive")
    if ihdr.width > _MAX_CHUNK_LENGTH or ihdr.height > _MAX_CHUNK_LENGTH:
        _reject("bad_ihdr", "IHDR dimensions exceed the PNG format limit")
    depths = _BIT_DEPTHS.get(ihdr.color_type)
    if depths is None:
        _reject("bad_ihdr", f"Unsupported PNG color type {ihdr.color_type}")
    if ihdr.bit_depth not in depths:
        _reject(
            "bad_ihdr",
            f"Bit depth {ihdr.bit_depth} is invalid for color type {ihdr.color_type}",
        )
    if ihdr.compression != 0:
        _reject("bad_ihdr", "Unsupported PNG compression method")
    if ihdr.filter_method != 0:
        _reject("bad_ihdr", "Unsupported PNG filter method")
    if ihdr.interlace not in (0, 1):
        _reject("bad_ihdr", "Unsupported PNG interlace method")


def _decoded_size(ihdr: _Ihdr) -> int:
    bits_per_pixel = _CHANNELS[ihdr.color_type] * ihdr.bit_depth
    if ihdr.interlace == 0:
        row_bytes = (ihdr.width * bits_per_pixel + 7) // 8
        return ihdr.height * (row_bytes + 1)
    total = 0
    for x_start, y_start, x_step, y_step in _ADAM7:
        pass_width = _pass_size(ihdr.width, x_start, x_step)
        pass_height = _pass_size(ihdr.height, y_start, y_step)
        if pass_width and pass_height:
            row_bytes = (pass_width * bits_per_pixel + 7) // 8
            total += pass_height * (row_bytes + 1)
    return total


def _pass_size(size: int, start: int, step: int) -> int:
    if size <= start:
        return 0
    return (size - start + step - 1) // step


def _byte_view(source: Blob) -> memoryview:
    view = source if isinstance(source, memoryview) else memoryview(source)
    if view.ndim != 1 or view.format != "B" or not view.contiguous:
        view = memoryview(view.tobytes())
    return view


def _policy_limits(policy: object) -> tuple[int, int]:
    if policy is None:
        return DEFAULT_MAX_BYTES, DEFAULT_MAX_PIXELS
    max_bytes = _policy_value(
        policy,
        ("max_bytes", "max_size_bytes", "byte_limit", "size_limit"),
        DEFAULT_MAX_BYTES,
    )
    max_pixels = _policy_value(
        policy,
        ("max_pixels", "pixel_limit", "max_image_pixels"),
        DEFAULT_MAX_PIXELS,
    )
    if not _positive_int(max_bytes):
        _reject("invalid_policy", "Attachment max_bytes must be a positive integer")
    if not _positive_int(max_pixels):
        _reject("invalid_policy", "Attachment max_pixels must be a positive integer")
    return max_bytes, max_pixels


def _policy_value(policy: object, names: tuple[str, ...], default: int) -> object:
    if isinstance(policy, Mapping):
        for name in names:
            if name in policy:
                return cast(Mapping[str, object], policy)[name]
        return default
    for name in names:
        if hasattr(policy, name):
            return cast(object, getattr(policy, name))
    return default


def _positive_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _reject(
    reason: str,
    message: str,
    *,
    cause: BaseException | None = None,
    **details: object,
) -> NoReturn:
    error = invalid_png(message, reason=reason, **details)
    if cause is None:
        raise error
    raise error from cause
