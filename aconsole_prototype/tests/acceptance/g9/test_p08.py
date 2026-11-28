"""P08: one semantic line across arbitrary PTY chunk cuts."""

from __future__ import annotations

from pathlib import Path

from contracts.stream_dto import StreamItem
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.pty.stream_normalizer import (
    LIMIT_KIND,
    LINE_KIND,
    OVERFLOW_DROP,
    StreamNormalizer,
    boundary_kind,
    bounded_tail,
)

_TAB = "tab-1"
_SOURCE = "pty"
_SAMPLE = "\x1b[?25l\x1b[31mПривет\x1b[0m мир\r\nещё\n\x1b[?25h".encode()
_LINES = ["Привет мир", "ещё"]
_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)
_CURSOR_LINES = ["Approve action? [y/N]", "y", "Done"]


def test_byte_cuts_keep_the_same_stream_items() -> None:
    raw = _SAMPLE
    limit = 64
    whole = _drive(raw, [raw], limit)
    assert _line_texts(whole[1]) == _LINES
    assert whole[2] == _LINES[-1]
    csi_cut = 1
    utf_cut = raw.index("П".encode()) + 1
    for cut in (csi_cut, utf_cut):
        head = _drive(raw[:cut], [raw[:cut]], limit)
        assert head[1] == ()
    for cut in range(1, len(raw)):
        split = _drive(raw, [raw[:cut], raw[cut:]], limit)
        assert split == whole
    singles = [raw[index : index + 1] for index in range(len(raw))]
    assert _drive(raw, singles, limit) == whole


def test_overlong_line_drops_until_newline_then_resumes() -> None:
    max_line = 4
    fit = "Ж" * max_line
    over = "Ж" * (max_line + 5)
    assert bounded_tail(len(fit), max_line=max_line) == (len(fit), False)
    assert bounded_tail(len(over), max_line=max_line) == (0, True)
    assert boundary_kind(fit, max_line=max_line, dropping=False) == LINE_KIND
    assert boundary_kind(over, max_line=max_line, dropping=False) == LIMIT_KIND
    assert boundary_kind("", max_line=max_line, dropping=True) == LIMIT_KIND
    assert boundary_kind(b"", max_line=max_line, dropping=False) == ""

    normalizer = StreamNormalizer(_TAB, _SOURCE, max_line=max_line)
    fitting = f"{fit}\n".encode()
    echo, items = normalizer.push(fitting)
    assert echo is fitting
    assert _line_texts(items) == [fit]
    assert normalizer.retained == 0

    head = over[: max_line + 1].encode()
    tail = over[max_line + 1 :].encode()
    echo, items = normalizer.push(head)
    assert echo is head
    assert items == ()
    assert normalizer.dropping is True
    assert normalizer.retained == bounded_tail(len(over), max_line=max_line)[0]
    assert normalizer.pending_line == ""
    held = normalizer.retained
    echo, items = normalizer.push(tail)
    assert echo is tail
    assert items == ()
    assert normalizer.retained == held
    assert held <= max_line

    done = b"\nDone\n"
    echo, items = normalizer.push(done)
    assert echo is done
    assert [item.kind for item in items] == [LIMIT_KIND, LINE_KIND]
    assert [item.tab_id for item in items] == [_TAB, _TAB]
    assert [item.source for item in items] == [_SOURCE, _SOURCE]
    assert _payload(items[0]) == {"max_line": max_line, "reason": OVERFLOW_DROP}
    assert _payload(items[1]) == {"text": "Done"}
    assert items[0].kind == boundary_kind(over, max_line=max_line, dropping=True)
    assert normalizer.last_visible_line == "Done"
    assert normalizer.dropping is False
    assert normalizer.retained == 0

    raw = f"{fit}\n{over}\nDone\n".encode()
    whole = _drive(raw, [raw], max_line)
    assert [item.kind for item in whole[1]] == [LINE_KIND, LIMIT_KIND, LINE_KIND]
    assert _line_texts(tuple(item for item in whole[1] if item.kind == LINE_KIND)) == [
        fit,
        "Done",
    ]
    pieces = [raw[index : index + 1] for index in range(len(raw))]
    assert _drive(raw, pieces, max_line)[1] == whole[1]
    for cut in range(1, len(raw)):
        assert _drive(raw, [raw[:cut], raw[cut:]], max_line)[1] == whole[1]


def test_cursor_fixture_last_visible_line_is_done() -> None:
    parts, expected = _cursor_screen()
    assert expected == "Done"
    raw = b"".join(parts)
    limit = 80
    whole = _drive(raw, [raw], limit, source="cursor")
    given = _drive(raw, list(parts), limit, source="cursor")
    singles = [raw[index : index + 1] for index in range(len(raw))]
    by_byte = _drive(raw, singles, limit, source="cursor")
    assert whole == given == by_byte
    assert _line_texts(whole[1], source="cursor") == _CURSOR_LINES
    assert whole[2] == "Done"
    assert b"\x1b[2KDone" in whole[0]


def _drive(
    raw: bytes,
    chunks: list[bytes],
    max_line: int,
    *,
    source: str = _SOURCE,
) -> tuple[bytes, tuple[StreamItem, ...], str]:
    normalizer = StreamNormalizer(_TAB, source, max_line=max_line)
    kept = bytearray()
    items: list[StreamItem] = []
    for chunk in chunks:
        echoed, produced = normalizer.push(chunk)
        assert echoed is chunk
        kept.extend(echoed)
        for item in produced:
            assert item.tab_id == _TAB
            assert item.source == source
        items.extend(produced)
    assert bytes(kept) == raw
    return bytes(kept), tuple(items), normalizer.last_visible_line


def _line_texts(items: tuple[StreamItem, ...], *, source: str = _SOURCE) -> list[str]:
    found: list[str] = []
    for item in items:
        assert item.tab_id == _TAB
        assert item.source == source
        assert item.kind == LINE_KIND
        text = _payload(item).get("text")
        assert isinstance(text, str)
        found.append(text)
    return found


def _payload(item: StreamItem) -> dict[str, JsonValue]:
    payload = JsonSerializer.loads(item.payload_json)
    assert isinstance(payload, dict)
    return payload


def _cursor_screen() -> tuple[tuple[bytes, ...], str]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    cursor = root["cursor"]
    assert isinstance(cursor, dict)
    raw_chunks = cursor["screen_chunks"]
    expected = cursor["expected_last_visible_line"]
    assert isinstance(raw_chunks, list)
    assert isinstance(expected, str)
    parts: list[bytes] = []
    for chunk in raw_chunks:
        assert isinstance(chunk, str)
        parts.append(chunk.encode())
    return tuple(parts), expected
