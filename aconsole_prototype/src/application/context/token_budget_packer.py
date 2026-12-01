"""Pack a step context into its hard byte budgets (I10).

The shaper produces three kinds of payload: a short handoff, a scoped file
slice, and an ordered collection of optional sections (dependency skeletons,
pinned concepts, and other supporting material). Each budget is measured on
UTF-8 bytes, and the package budget also includes every serialization
delimiter that will actually be sent on the wire.

``handoff`` is a summary: when it is one byte over 1600 B it is shortened on a
complete UTF-8 code-point boundary, never inside a character. ``graph_slice``
is a mandatory code slice; an over-budget slice is rejected with
:class:`ContextBudgetError` instead of being silently broken. Mandatory extra
sections are packed before optional ones. If a mandatory section cannot fit
the 256 KiB package, packing fails with the same typed error. Optional
sections are ordered by ``(priority, kind, id)`` and are included only when
their complete framed form fits; a section that does not fit is omitted and
reported in :attr:`PackedContext.omitted`.

The wire format is deliberately small and unambiguous::

    b"ACONSOLE-CTX/1\\n"
    for each section:
        b"S" <header-bytes> b":" <json-header> b"\\n" <body-bytes>

The JSON header carries the body length, so no body byte can be confused with
a delimiter. Decoding is strict UTF-8 and rejects a truncated or over-budget
frame rather than repairing it.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import ClassVar, cast

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

__all__ = [
    "BudgetExceededError",
    "ContextBudgetError",
    "ContextBudgetExceeded",
    "InvalidPackedContext",
    "MAX_FILE_SLICE_BYTES",
    "MAX_GRAPH_SLICE_BYTES",
    "MAX_HANDOFF_BYTES",
    "MAX_PACKAGE_BYTES",
    "MAX_TOTAL_BYTES",
    "PackedContext",
    "Section",
    "TokenBudgetPacker",
    "WIRE_MAGIC",
    "decode_wire",
    "encode_section",
    "encode_sections",
    "pack",
    "section_wire_size",
]

MAX_HANDOFF_BYTES = 1600
MAX_GRAPH_SLICE_BYTES = 24576
MAX_FILE_SLICE_BYTES = MAX_GRAPH_SLICE_BYTES
MAX_TOTAL_BYTES = 262144
MAX_PACKAGE_BYTES = MAX_TOTAL_BYTES

WIRE_MAGIC = b"ACONSOLE-CTX/1\n"
_HANDOFF_KIND = "handoff"
_GRAPH_SLICE_KIND = "graph_slice"


class ContextBudgetError(AconsoleError):
    """A mandatory context payload does not fit its declared byte budget.

    ``details`` always contains ``limit``, ``actual``, and ``section``. The
    error is an :class:`AconsoleError` so transport adapters can surface the
    canonical validation response, while callers that only care about the
    budget can catch this narrower type.
    """


ContextBudgetExceeded = ContextBudgetError
BudgetExceededError = ContextBudgetError


class InvalidPackedContext(ValueError):
    """Wire bytes are malformed or do not match the context wire schema."""


@dataclass(frozen=True, slots=True, init=False)
class Section:
    """One addressable part of a packed context.

    ``priority`` is ascending: lower values are considered first. Declarations
    with the same priority fall back to ``kind`` and then ``id`` so packing is
    deterministic for any input order. ``mandatory`` sections are never
    silently dropped: if one cannot fit the package, packing raises.

    ``name``/``key``, ``text``/``content``/``value``, ``order``/``rank``, and
    ``required`` are accepted as friendly aliases for ``kind``/``id``,
    ``body``, ``priority``, and ``mandatory``. They keep simple fixtures and
    records from adjacent cards usable without an adapter.
    """

    kind: str
    id: str
    body: str
    priority: int
    mandatory: bool

    def __init__(
        self,
        kind: str = "",
        id: str = "",
        body: str = "",
        *,
        name: str | None = None,
        key: str | None = None,
        text: str | None = None,
        content: str | None = None,
        value: str | None = None,
        priority: int = 0,
        order: int | None = None,
        rank: int | None = None,
        mandatory: bool = False,
        required: bool | None = None,
    ) -> None:
        resolved_kind = kind or name or key or "section"
        resolved_id = id or key or name or resolved_kind
        resolved_body = body
        if not resolved_body:
            resolved_body = next(
                (candidate for candidate in (text, content, value) if candidate is not None),
                "",
            )
        if not resolved_kind:
            raise ValueError("section kind must be a non-empty string")
        if not resolved_id:
            raise ValueError("section id must be a non-empty string")

        resolved_priority = priority
        if not resolved_priority:
            if order is not None:
                resolved_priority = order
            elif rank is not None:
                resolved_priority = rank
        resolved_mandatory = mandatory or bool(required)

        object.__setattr__(self, "kind", resolved_kind)
        object.__setattr__(self, "id", resolved_id)
        object.__setattr__(self, "body", resolved_body)
        object.__setattr__(self, "priority", int(resolved_priority))
        object.__setattr__(self, "mandatory", resolved_mandatory)

    @property
    def size_bytes(self) -> int:
        """Return the UTF-8 size of the body, without framing bytes."""
        return len(_body_bytes(self.body, f"section {self.id}"))


@dataclass(frozen=True, slots=True)
class PackedContext:
    """A context that already satisfies all three byte budgets."""

    handoff: str
    graph_slice: str
    sections: tuple[Section, ...]
    handoff_truncated: bool = False
    omitted: tuple[Section, ...] = ()

    @property
    def handoff_text(self) -> str:
        """Alias used by the envelope-facing code."""
        return self.handoff

    @property
    def file_slice_text(self) -> str:
        """Alias used by the envelope-facing code."""
        return self.graph_slice

    @property
    def dependency_skeletons(self) -> dict[str, str]:
        """Return accepted non-mandatory sections keyed by their ids."""
        return {section.id: section.body for section in self.sections if not section.mandatory}

    @property
    def total_bytes(self) -> int:
        """Return the exact wire size, including all delimiters."""
        return len(self.to_wire())

    @property
    def wire(self) -> bytes:
        """Return the canonical UTF-8 wire representation."""
        return self.to_wire()

    def to_wire(self) -> bytes:
        """Serialize this context to its canonical length-prefixed wire form."""
        frames = [
            _section_frame(
                _HANDOFF_KIND,
                _HANDOFF_KIND,
                0,
                True,
                self.handoff,
            ),
            _section_frame(
                _GRAPH_SLICE_KIND,
                _GRAPH_SLICE_KIND,
                0,
                True,
                self.graph_slice,
            ),
        ]
        frames.extend(
            _section_frame(
                section.kind,
                section.id,
                section.priority,
                section.mandatory,
                section.body,
            )
            for section in _ordered_sections(self.sections)
        )
        return WIRE_MAGIC + b"".join(frames)

    def to_text(self) -> str:
        """Decode the wire bytes strictly."""
        return self.to_wire().decode("utf-8")

    def __len__(self) -> int:
        return self.total_bytes

    @classmethod
    def from_wire(cls, data: bytes | bytearray | memoryview | str) -> PackedContext:
        """Parse a packed context, rejecting malformed or oversized wire data."""
        return decode_wire(data)


def pack(
    handoff: str,
    graph_slice: str,
    sections: tuple[Section, ...] = (),
) -> PackedContext:
    """Pack ``handoff``, ``graph_slice``, and ``sections`` into byte budgets.

    The handoff is shortened at a code-point boundary when it exceeds 1600 B.
    The graph slice is mandatory and must fit 24 KiB. Additional mandatory
    sections are packed before optional sections; optional sections are ordered
    by ``(priority, kind, id)`` and admitted only when their complete framed
    form fits the remaining 256 KiB. A mandatory section that does not fit
    raises :class:`ContextBudgetError`; an optional one is omitted.
    """
    trimmed_handoff, handoff_truncated = _truncate_utf8(
        handoff,
        MAX_HANDOFF_BYTES,
        "handoff",
    )
    graph_bytes = _body_bytes(graph_slice, "graph_slice")
    if len(graph_bytes) > MAX_GRAPH_SLICE_BYTES:
        raise _too_large(
            section="graph_slice",
            limit=MAX_GRAPH_SLICE_BYTES,
            actual=len(graph_bytes),
            hint="Request a narrower scoped code slice instead of the full file.",
        )

    base_size = (
        len(WIRE_MAGIC)
        + _frame_size(_HANDOFF_KIND, _HANDOFF_KIND, 0, True, trimmed_handoff)
        + _frame_size(
            _GRAPH_SLICE_KIND,
            _GRAPH_SLICE_KIND,
            0,
            True,
            graph_slice,
        )
    )
    if base_size > MAX_TOTAL_BYTES:
        raise _too_large(
            section="package",
            limit=MAX_TOTAL_BYTES,
            actual=base_size,
            hint="Shorten the handoff or request a smaller graph slice.",
        )

    mandatory, optional = _partition_sections(sections)
    used = base_size
    accepted: list[Section] = []
    omitted: list[Section] = []

    for section in mandatory:
        section_size = _frame_size(
            section.kind,
            section.id,
            section.priority,
            section.mandatory,
            section.body,
        )
        if section_size > MAX_TOTAL_BYTES - used:
            raise _too_large(
                section=section.id,
                limit=MAX_TOTAL_BYTES,
                actual=used + section_size,
                hint="Remove or shorten mandatory context sections.",
                details={"kind": section.kind},
            )
        accepted.append(section)
        used += section_size

    for section in optional:
        section_size = _frame_size(
            section.kind,
            section.id,
            section.priority,
            section.mandatory,
            section.body,
        )
        if section_size <= MAX_TOTAL_BYTES - used:
            accepted.append(section)
            used += section_size
        else:
            omitted.append(section)

    packed = PackedContext(
        handoff=trimmed_handoff,
        graph_slice=graph_slice,
        sections=tuple(accepted),
        handoff_truncated=handoff_truncated,
        omitted=tuple(omitted),
    )
    # ``to_wire`` is the single source of truth for the package budget. The
    # incremental accounting above is an optimization; never return when the
    # actual serialization disagrees with it.
    if packed.total_bytes > MAX_TOTAL_BYTES:
        raise _too_large(
            section="package",
            limit=MAX_TOTAL_BYTES,
            actual=packed.total_bytes,
            hint="Shorten the handoff or remove context sections.",
        )
    return packed


class TokenBudgetPacker:
    """Class facade for callers that prefer the packer as a service."""

    MAX_HANDOFF_BYTES: ClassVar[int] = MAX_HANDOFF_BYTES
    MAX_FILE_SLICE_BYTES: ClassVar[int] = MAX_GRAPH_SLICE_BYTES
    MAX_GRAPH_SLICE_BYTES: ClassVar[int] = MAX_GRAPH_SLICE_BYTES
    MAX_TOTAL_BYTES: ClassVar[int] = MAX_TOTAL_BYTES
    MAX_PACKAGE_BYTES: ClassVar[int] = MAX_PACKAGE_BYTES

    @classmethod
    def pack(
        cls,
        handoff: str,
        graph_slice: str,
        sections: tuple[Section, ...] = (),
    ) -> PackedContext:
        """Pack one context envelope; see :func:`pack`."""
        return pack(handoff, graph_slice, sections)

    @staticmethod
    def section_size(section: Section) -> int:
        """Return the complete framed size of ``section``."""
        return section_wire_size(section)


def encode_section(section: Section) -> bytes:
    """Return one section in the canonical I10 length-prefixed wire frame.

    The frame is self-delimiting: its JSON header carries the body byte count,
    so a body may contain any UTF-8 text, including the ``S``/``:``/newline
    sequences used by the framing itself.
    """
    return _section_frame(
        section.kind,
        section.id,
        section.priority,
        section.mandatory,
        section.body,
    )


def encode_sections(sections: Iterable[Section]) -> bytes:
    """Return the canonical I10 frames for ``sections`` in the given order.

    The function does not sort: callers that need a deterministic prefix sort
    the sections first. It never adds a document magic, so the result can be
    embedded after a caller-owned schema marker.
    """
    return b"".join(encode_section(section) for section in sections)


def section_wire_size(section: Section) -> int:
    """Return the exact number of wire bytes a section occupies."""
    return len(encode_section(section))


def decode_wire(data: bytes | bytearray | memoryview | str) -> PackedContext:
    """Parse and validate a packed context from its wire bytes."""
    raw = _wire_bytes(data)
    if len(raw) > MAX_TOTAL_BYTES:
        raise _too_large(
            section="package",
            limit=MAX_TOTAL_BYTES,
            actual=len(raw),
            hint="The wire payload is larger than the context package budget.",
        )
    if not raw.startswith(WIRE_MAGIC):
        raise InvalidPackedContext("context wire does not start with the v1 magic")

    frames = tuple(_parse_frames(raw))
    if len(frames) < 2:
        raise InvalidPackedContext("context wire must contain handoff and graph_slice")

    handoff_frame = frames[0]
    graph_frame = frames[1]
    if handoff_frame[0] != _HANDOFF_KIND or handoff_frame[1] != _HANDOFF_KIND:
        raise InvalidPackedContext("first frame is not the handoff section")
    if graph_frame[0] != _GRAPH_SLICE_KIND or graph_frame[1] != _GRAPH_SLICE_KIND:
        raise InvalidPackedContext("second frame is not the graph_slice section")

    handoff = handoff_frame[4]
    graph_slice = graph_frame[4]
    if len(_body_bytes(handoff, "handoff")) > MAX_HANDOFF_BYTES:
        raise _too_large(
            section="handoff",
            limit=MAX_HANDOFF_BYTES,
            actual=len(_body_bytes(handoff, "handoff")),
            hint="The wire handoff exceeds its byte budget.",
        )
    if len(_body_bytes(graph_slice, "graph_slice")) > MAX_GRAPH_SLICE_BYTES:
        raise _too_large(
            section="graph_slice",
            limit=MAX_GRAPH_SLICE_BYTES,
            actual=len(_body_bytes(graph_slice, "graph_slice")),
            hint="The wire graph slice exceeds its byte budget.",
        )

    sections = tuple(
        Section(
            kind=kind,
            id=section_id,
            body=body,
            priority=priority,
            mandatory=mandatory,
        )
        for kind, section_id, priority, mandatory, body in frames[2:]
    )
    return PackedContext(
        handoff=handoff,
        graph_slice=graph_slice,
        sections=sections,
    )


def _partition_sections(
    sections: tuple[Section, ...],
) -> tuple[tuple[Section, ...], tuple[Section, ...]]:
    mandatory: list[Section] = []
    optional: list[Section] = []
    for section in sections:
        if section.mandatory:
            mandatory.append(section)
        else:
            optional.append(section)
    key = _section_sort_key
    return tuple(sorted(mandatory, key=key)), tuple(sorted(optional, key=key))


def _ordered_sections(sections: tuple[Section, ...]) -> tuple[Section, ...]:
    mandatory, optional = _partition_sections(sections)
    return mandatory + optional


def _section_sort_key(section: Section) -> tuple[int, str, str, str]:
    return (section.priority, section.kind, section.id, section.body)


def _section_frame(
    kind: str,
    section_id: str,
    priority: int,
    mandatory: bool,
    body: str,
) -> bytes:
    body_bytes = _body_bytes(body, f"section {section_id}")
    header = json.dumps(
        {
            "id": section_id,
            "kind": kind,
            "mandatory": mandatory,
            "priority": priority,
            "size": len(body_bytes),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return b"S" + str(len(header)).encode("ascii") + b":" + header + b"\n" + body_bytes


def _frame_size(
    kind: str,
    section_id: str,
    priority: int,
    mandatory: bool,
    body: str,
) -> int:
    return len(_section_frame(kind, section_id, priority, mandatory, body))


def _parse_frames(
    raw: bytes,
) -> Iterator[tuple[str, str, int, bool, str]]:
    position = len(WIRE_MAGIC)
    while position < len(raw):
        if raw[position : position + 1] != b"S":
            raise InvalidPackedContext(f"expected a section marker at byte {position}")
        colon = raw.find(b":", position + 1)
        if colon < 0:
            raise InvalidPackedContext("section header length is missing")
        digits = raw[position + 1 : colon]
        if not digits.isdigit():
            raise InvalidPackedContext("section header length is not decimal")
        header_size = int(digits)
        header_start = colon + 1
        header_end = header_start + header_size
        if header_end + 1 > len(raw):
            raise InvalidPackedContext("section header is truncated")
        if raw[header_end : header_end + 1] != b"\n":
            raise InvalidPackedContext("section header is not newline terminated")

        header_text = raw[header_start:header_end].decode("utf-8")
        try:
            parsed = cast(object, json.loads(header_text))
        except json.JSONDecodeError as error:
            raise InvalidPackedContext("section header is not valid JSON") from error
        if not isinstance(parsed, dict):
            raise InvalidPackedContext("section header must be a JSON object")
        header = cast(dict[str, object], parsed)

        kind = header.get("kind")
        section_id = header.get("id")
        priority = header.get("priority")
        mandatory = header.get("mandatory")
        body_size = header.get("size")
        if not isinstance(kind, str) or not kind:
            raise InvalidPackedContext("section header has no kind")
        if not isinstance(section_id, str) or not section_id:
            raise InvalidPackedContext("section header has no id")
        if not isinstance(priority, int) or isinstance(priority, bool):
            raise InvalidPackedContext("section header priority is not an integer")
        if not isinstance(mandatory, bool):
            raise InvalidPackedContext("section header mandatory is not a boolean")
        if not isinstance(body_size, int) or isinstance(body_size, bool) or body_size < 0:
            raise InvalidPackedContext("section header size is not a non-negative integer")

        body_start = header_end + 1
        body_end = body_start + body_size
        if body_end > len(raw):
            raise InvalidPackedContext("section body is truncated")
        body = raw[body_start:body_end].decode("utf-8")
        yield kind, section_id, priority, mandatory, body
        position = body_end


def _body_bytes(text: str, location: str) -> bytes:
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ContextBudgetError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"{location} is not valid UTF-8: {error.reason}",
            hint="Replace unpaired surrogates with valid Unicode text.",
            details={"section": location, "reason": "invalid_utf8"},
        ) from error


def _wire_bytes(data: bytes | bytearray | memoryview | str) -> bytes:
    if isinstance(data, str):
        return _body_bytes(data, "wire")
    return bytes(data)


def _truncate_utf8(text: str, limit: int, location: str) -> tuple[str, bool]:
    raw = _body_bytes(text, location)
    if len(raw) <= limit:
        return text, False
    cut = raw[:limit]
    while cut:
        try:
            return cut.decode("utf-8"), True
        except UnicodeDecodeError:
            cut = cut[:-1]
    return "", True


def _too_large(
    *,
    section: str,
    limit: int,
    actual: int,
    hint: str,
    details: dict[str, object] | None = None,
) -> ContextBudgetError:
    payload: dict[str, object] = {
        "section": section,
        "limit": limit,
        "actual": actual,
    }
    if details:
        payload.update(details)
    return ContextBudgetError(
        code=ErrorCode.RESPONSE_TOO_LARGE,
        category=ErrorCategory.VALIDATION,
        message=(f"context section {section!r} needs {actual} bytes, but the limit is {limit}"),
        hint=hint,
        details=payload,
    )


# A descriptive alias for callers that think in terms of the framed section,
# not the whole document.
encoded_section_size = section_wire_size
