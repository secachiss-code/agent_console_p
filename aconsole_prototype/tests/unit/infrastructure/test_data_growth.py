"""Data that must not grow without end: texts, free pages, histories, buffers."""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path

import msgspec

from contracts.finding_fix_dto import FixItem, FixTarget, TrendPoint
from infrastructure.agents.dialog_files import dialog_path, forget_dialogs, read_dialog_cached
from infrastructure.persistence.code_change_reads import local_patch
from infrastructure.persistence.code_facts_store import note_change
from infrastructure.persistence.database_compaction import compact
from infrastructure.persistence.fix_history import FixHistory
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.stored_text_store import (
    MAX_DATA_TEXT,
    forget_texts,
    keeps_text,
    stored_text,
)
from infrastructure.pty.terminal_ring_buffer import TerminalRingBuffer

_TARGET = FixTarget(extension_id="ruff", check_id="lint", rule="F841", path="a.py", line=2,
                    message="unused", severity="error")


def test_only_large_data_files_lose_their_text(tmp_path: Path) -> None:
    assert keeps_text("a/big.py", 900_000) and keeps_text("small.json", MAX_DATA_TEXT)
    assert not keeps_text("a/Big.JSON", MAX_DATA_TEXT + 1)
    path = tmp_path / "state.db"
    upgrade(path)
    with closing(sqlite3.connect(path)) as connection:
        for name, text in (("data/big.json", "needle " * 20_000), ("a.py", "needle"), ("+", "x")):
            _ = connection.execute("INSERT INTO files_fts (path, content_snippet) VALUES (?, ?)",
                                   (name, text))
            _ = connection.execute(
                "INSERT INTO code_files (path, language, interface_hash, body_hash, loc, "
                + "last_indexed_epoch_ms) VALUES (?, '', '', 'old', 1, 1)", (name,))
            _ = connection.execute(
                "INSERT INTO file_inventory (path, digest, size, state, error, revision) "
                + "VALUES (?, 'old', ?, 'text', '', 1)", (name, len(text)))
        assert forget_texts(connection, ("data/big.json", "gone.json"), 5) == 2
        assert [stored_text(connection, name) for name in ("data/big.json", "a.py", "+", "no")] \
            == ["", "needle", "x", None]
        found = connection.execute(
            "SELECT path FROM files_fts WHERE files_fts MATCH 'needle'").fetchall()
        assert found == [("a.py",)]
        # A text that was not stored is not an empty base of a comparison.
        note_change(connection, "data/big.json", "new", keep_text=True)
        note_change(connection, "a.py", "new", keep_text=True)
        assert "не хранится" in str(local_patch(connection, "data/big.json")["note"])
        kept = connection.execute("SELECT path, text FROM code_baselines").fetchall()
        assert kept == [("a.py", "needle")]


def test_free_pages_go_back_to_the_disk(tmp_path: Path) -> None:
    path = tmp_path / "state.db"
    with closing(sqlite3.connect(path)) as connection:
        _ = connection.execute("PRAGMA journal_mode = WAL")
        _ = connection.execute("CREATE TABLE big (value BLOB)")
        _ = connection.executemany("INSERT INTO big VALUES (?)",
                                   ((bytes(1024 * 1024),) for _ in range(60)))
        connection.commit()
        assert not compact(path)  # Nothing is free yet.
        _ = connection.execute("DELETE FROM big WHERE rowid > 5")
        connection.commit()
    before = path.stat().st_size
    assert compact(path) and path.stat().st_size < before // 5
    assert not compact(path) and not compact(tmp_path / "absent.db")
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT count(*) FROM big").fetchone() == (5,)
        # Somebody else holds the database: it stays as it is, and the project still opens.
        _ = connection.execute("DELETE FROM big")


def test_history_keeps_the_newest_and_skips_damaged_lines(tmp_path: Path) -> None:
    history = FixHistory(tmp_path)
    for number in range(230):
        state = "review" if number == 0 else "applied"
        history.save(FixItem(fix_id=f"fix_{number}", target=_TARGET, state=state, method="safe"))
        history.keep_text(f"fix_{number}", "diff", "d")
    events = tmp_path / "events"
    events.mkdir()
    for name in ("fix_1_1.jsonl", "fix_229_1.jsonl"):
        (events / name).touch()
    _ = (tmp_path / "trend.jsonl").write_bytes(
        b'{"broken\n' + msgspec.json.encode(TrendPoint(at_ms=5, errors=1, warnings=2)) + b"\n")
    again = FixHistory(tmp_path)
    assert len(again.items) == 201 and "fix_0" in again.items and "fix_29" not in again.items
    assert [point.at_ms for point in again.trend] == [5]
    assert again.text("fix_0", "diff") == "d" and again.text("fix_1", "diff") == ""
    assert [path.name for path in events.iterdir()] == ["fix_229_1.jsonl"]
    assert FixHistory(tmp_path).items.keys() == again.items.keys()


def test_ring_buffer_keeps_the_tail_cheaply() -> None:
    small = TerminalRingBuffer(10)
    for chunk in (b"abc", b"", b"defgh", b"ijkl", b"m"):
        small.write(chunk)
    assert small.snapshot() == b"defghijklm"
    small.write(b"0123456789ABCDEF")
    assert small.snapshot() == b"6789ABCDEF"
    large, model = TerminalRingBuffer(), bytearray()
    started = time.process_time()
    for number in range(20_000):
        chunk = bytes((number % 251,)) * (number % 700)
        large.write(chunk)
        model += chunk
    assert time.process_time() - started < 0.5
    assert large.snapshot() == bytes(model[-2 * 1024 * 1024:])


def test_dialogs_of_a_deleted_session_go(tmp_path: Path) -> None:
    settings = tmp_path / "settings.db"
    mine = [dialog_path(settings, "p", "s", profile) for profile in ("codex", "claude")]
    other = dialog_path(settings, "p", "other", "codex")
    other.parent.mkdir()
    for path in (*mine, other):
        _ = path.write_text('{"provider_id": "x"}', encoding="utf-8")
        assert read_dialog_cached(path)
    forget_dialogs(settings, "p", "s", ("codex", "claude", "never-used"))
    assert [path.exists() for path in (*mine, other)] == [False, False, True]
    assert read_dialog_cached(mine[0]) == {}
