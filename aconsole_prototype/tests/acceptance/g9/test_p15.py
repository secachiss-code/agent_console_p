"""P15: yield each finished Codex rollout line once.

P10 reads through this cursor. A repeat of an unchanged file is empty.
Rotation and truncation start a new cursor and do not keep the old tail.
"""

from __future__ import annotations

from compression import zstd
from pathlib import Path

from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.codex_rollout_tail import CodexRolloutTail, LineLimit
from infrastructure.pty.stream_normalizer import LIMIT_KIND, OVERFLOW_DROP

_CASES = (
    Path(__file__).resolve().parents[4]
    / ".project"
    / "docs"
    / "plan"
    / "reference"
    / "cli-cases.json"
)
_FIT = 64


def test_fixture_chunks_emit_each_complete_line_once(tmp_path: Path) -> None:
    chunks, batches = _codex_tail()
    path = tmp_path / "rollout.jsonl"
    reader = CodexRolloutTail(max_line=_FIT)
    _ = path.write_bytes(chunks[0])

    assert reader.read(path) == batches[0]
    assert reader.tail == b'{"cut":'
    assert reader.position == len(chunks[0])
    cursor = reader.position
    source = reader.source_id
    assert source is not None

    assert reader.read(path) == ()
    assert reader.position == cursor
    assert reader.tail == b'{"cut":'
    assert reader.source_id == source

    with path.open("ab") as handle:
        _ = handle.write(chunks[1])
    assert reader.read(path) == batches[1]
    assert reader.tail == b""
    assert reader.position == len(chunks[0]) + len(chunks[1])
    assert reader.source_id == source
    assert reader.read(path) == ()


def test_next_file_does_not_keep_the_old_tail(tmp_path: Path) -> None:
    chunks, batches = _codex_tail()
    first = tmp_path / "rollout-1.jsonl"
    second = tmp_path / "rollout-2.jsonl"
    reader = CodexRolloutTail(max_line=_FIT)
    _ = first.write_bytes(chunks[0])
    assert reader.read(first) == batches[0]
    assert reader.tail == b'{"cut":'
    previous = reader.source_id

    body = b'{"fresh":true}\n\n{"next":2}\n'
    _ = second.write_bytes(body)
    assert reader.read(second) == (b'{"fresh":true}', b'{"next":2}')
    assert reader.tail == b""
    assert reader.source_id != previous
    assert reader.position == len(body)
    assert reader.read(second) == ()


def test_truncated_file_drops_the_previous_tail(tmp_path: Path) -> None:
    chunks, batches = _codex_tail()
    path = tmp_path / "rollout.jsonl"
    reader = CodexRolloutTail(max_line=_FIT)
    _ = path.write_bytes(chunks[0])
    assert reader.read(path) == batches[0]
    assert reader.tail == b'{"cut":'
    source = reader.source_id
    held = reader.position

    rewritten = b'{"next":1}\n'
    _ = path.write_bytes(rewritten)
    assert path.stat().st_size < held
    assert reader.read(path) == (b'{"next":1}',)
    assert reader.tail == b""
    assert reader.source_id == source
    assert reader.position == len(rewritten)
    assert reader.position < held
    assert reader.read(path) == ()


def test_zstd_emits_the_same_lines_once(tmp_path: Path) -> None:
    chunks, batches = _codex_tail()
    path = tmp_path / "rollout.jsonl.zst"
    reader = CodexRolloutTail(max_line=_FIT)
    _ = path.write_bytes(zstd.compress(chunks[0]))

    assert reader.read(path) == batches[0]
    assert reader.tail == b'{"cut":'
    assert reader.position == len(chunks[0])
    assert reader.position != path.stat().st_size
    assert reader.read(path) == ()
    assert reader.position == len(chunks[0])

    with path.open("ab") as handle:
        _ = handle.write(zstd.compress(chunks[1]))
    assert reader.read(path) == batches[1]
    assert reader.tail == b""
    assert reader.position == len(chunks[0]) + len(chunks[1])
    assert reader.read(path) == ()

    both = tmp_path / "both.jsonl.zst"
    _ = both.write_bytes(zstd.compress(chunks[0]) + zstd.compress(chunks[1]))
    once = CodexRolloutTail(max_line=_FIT)
    assert once.read(both) == batches[0] + batches[1]
    assert once.tail == b""
    assert once.position == len(chunks[0]) + len(chunks[1])
    assert once.read(both) == ()


def test_overlong_line_reports_once_then_reads_the_next(tmp_path: Path) -> None:
    limit = 8
    short = b'{"ok":1}'
    path = tmp_path / "rollout.jsonl"
    reader = CodexRolloutTail(max_line=limit)
    payload = (b"o" * (limit + 1)) + b"\n" + short + b"\n"
    _ = path.write_bytes(payload)
    assert reader.read(path) == (_limit(limit), short)
    assert reader.tail == b""
    assert reader.position == len(payload)
    assert reader.read(path) == ()

    exact = b"e" * limit
    bounded = tmp_path / "bounded.jsonl"
    other = CodexRolloutTail(max_line=limit)
    body = exact + b"\n" + (b"o" * (limit + 1)) + b"\n" + b"s\n"
    _ = bounded.write_bytes(body)
    assert other.read(bounded) == (exact, _limit(limit), b"s")

    split = tmp_path / "split.jsonl"
    third = CodexRolloutTail(max_line=limit)
    _ = split.write_bytes(b"o" * (limit + 1))
    assert third.read(split) == ()
    assert third.tail == b""
    assert third.position == limit + 1
    with split.open("ab") as handle:
        _ = handle.write(b"oooo\n" + short + b"\n")
    assert third.read(split) == (_limit(limit), short)
    assert third.tail == b""


def test_zstd_limit_counts_decompressed_bytes(tmp_path: Path) -> None:
    line = b"o" * 200
    short = b"ok"
    payload = line + b"\n" + short + b"\n"
    blob = zstd.compress(payload)
    limit = len(blob)
    assert len(line) > limit
    path = tmp_path / "rollout.jsonl.zst"
    _ = path.write_bytes(blob)
    reader = CodexRolloutTail(max_line=limit)
    assert reader.read(path) == (_limit(limit), short)
    assert reader.position == len(payload)
    assert reader.position > path.stat().st_size
    assert reader.tail == b""
    assert reader.read(path) == ()


def _limit(max_line: int) -> LineLimit:
    return LineLimit(kind=LIMIT_KIND, max_line=max_line, reason=OVERFLOW_DROP)


def _codex_tail() -> tuple[tuple[bytes, ...], tuple[tuple[bytes, ...], ...]]:
    root = JsonSerializer.loads(_CASES.read_text(encoding="utf-8"))
    assert isinstance(root, dict)
    codex = root["codex"]
    assert isinstance(codex, dict)
    raw_chunks = codex["tail_chunks"]
    raw_batches = codex["expected_tail_batches"]
    assert isinstance(raw_chunks, list)
    assert isinstance(raw_batches, list)
    chunks = tuple(_as_bytes(_as_str(item)) for item in raw_chunks)
    batches = tuple(_batch(item) for item in raw_batches)
    assert chunks == (b'{"ok":true}\n{"cut":', b'1}\n')
    assert batches == ((b'{"ok":true}',), (b'{"cut":1}',))
    return chunks, batches


def _batch(value: JsonValue) -> tuple[bytes, ...]:
    assert isinstance(value, list)
    return tuple(_as_bytes(_as_str(item)) for item in value)


def _as_str(value: JsonValue) -> str:
    assert isinstance(value, str)
    return value


def _as_bytes(value: str) -> bytes:
    return value.encode()
