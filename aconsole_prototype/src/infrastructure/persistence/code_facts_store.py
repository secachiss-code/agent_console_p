"""Write the language, role, function metrics and change history of indexed files.

``note_change`` must run before the file's index row is replaced: it compares the
saved hash with the new one, so a reindex of equal bytes changes nothing and the
order of changes stays as it was. For a project without Git it keeps the text the
file had before its first change, as the base of the local comparison.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from contextlib import closing

from domain.analysis.code_facts_dto import FileMetrics, RoleHints, Verdict
from domain.analysis.file_roles import classify_role
from infrastructure.persistence.stored_text_store import stored_text

BASELINE_LIMIT = 100 * 1024 * 1024
_EMPTY = hashlib.sha256(b"").hexdigest()


def save_facts(
    connection: sqlite3.Connection, path: str, language: Verdict, role: Verdict, lines: int,
    metrics: FileMetrics,
) -> None:
    """A file with a syntax error keeps the functions measured before."""
    _ = connection.execute(
        """INSERT INTO code_file_facts (path, language, language_source, language_detail, role,
        role_source, role_detail, lines, inline_tests, metrics)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET
        language = excluded.language, language_source = excluded.language_source,
        language_detail = excluded.language_detail, role = excluded.role,
        role_source = excluded.role_source, role_detail = excluded.role_detail,
        lines = excluded.lines, metrics = excluded.metrics,
        inline_tests = CASE WHEN excluded.metrics = 'syntax_error' THEN inline_tests
            ELSE excluded.inline_tests END""",
        (path, language.value, language.source, language.detail, role.value, role.source,
         role.detail, lines, metrics.inline_tests, metrics.status))
    if metrics.status == "syntax_error":
        return
    _ = connection.execute("DELETE FROM code_functions WHERE path = ?", (path,))
    _ = connection.executemany(
        """INSERT OR REPLACE INTO code_functions
        (path, qualname, name, line_start, line_end, complexity, points, test)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        [(path, item.qualname, item.name, item.line_start, item.line_end, item.complexity,
          json.dumps([[point.kind, point.line] for point in item.points]), int(item.test))
         for item in metrics.functions])


def note_change(
    connection: sqlite3.Connection, path: str, digest: str, *, keep_text: bool,
) -> None:
    """Record that ``path`` now has ``digest``; nothing when the saved file is equal."""
    with closing(connection.execute(
        "SELECT body_hash FROM code_files WHERE path = ?", (path,))) as cursor:
        row: tuple[object] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    previous = "" if row is None else str(row[0])
    if previous == digest:
        return
    base = _baseline_hash(connection, path)
    if base == digest:
        _forget(connection, path)
        return
    if keep_text and row is not None and base is None:
        _keep_stored(connection, path, previous)
    _record(connection, path, "modified" if row is not None else "added", digest, previous)


def _keep_stored(connection: sqlite3.Connection, path: str, digest: str) -> None:
    """An empty text of a file that is not empty was not stored: it is no base for a diff."""
    text = stored_text(connection, path)
    if text is not None and (text or digest == _EMPTY):
        _keep(connection, path, digest, text)


def note_removal(connection: sqlite3.Connection, path: str, *, track: bool = True,
                 keep_text: bool = False) -> None:
    with closing(connection.execute(
        "SELECT body_hash FROM code_files WHERE path = ?", (path,))) as cursor:
        row: tuple[object] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    _ = connection.execute("DELETE FROM code_file_facts WHERE path = ?", (path,))
    _ = connection.execute("DELETE FROM code_functions WHERE path = ?", (path,))
    if row is None or not track:
        return
    if keep_text and _baseline_hash(connection, path) is None:
        _keep_stored(connection, path, str(row[0]))
    _record(connection, path, "removed", "", str(row[0]))


def role_hints(connection: sqlite3.Connection, test_roots: tuple[str, ...] = ()) -> RoleHints:
    with closing(connection.execute("SELECT pattern, role FROM code_role_overrides")) as cursor:
        rows: list[tuple[str, str]] = cursor.fetchall()
    return RoleHints(tuple((str(pattern), str(role)) for pattern, role in rows), test_roots)


def set_override(connection: sqlite3.Connection, pattern: str, role: str | None,
                 test_roots: tuple[str, ...] = ()) -> int:
    """Set or clear (``role=None``) a person's role and reclassify; returns changed files."""
    if role is None:
        _ = connection.execute("DELETE FROM code_role_overrides WHERE pattern = ?", (pattern,))
    else:
        _ = connection.execute(
            """INSERT INTO code_role_overrides (pattern, role, set_at_ms) VALUES (?, ?, ?)
            ON CONFLICT(pattern) DO UPDATE SET
            role = excluded.role, set_at_ms = excluded.set_at_ms""",
            (pattern, role, time.time_ns() // 1_000_000))
    return reclassify(connection, role_hints(connection, test_roots))


def reclassify(connection: sqlite3.Connection, hints: RoleHints) -> int:
    with closing(connection.execute(
        "SELECT path, role, role_source, role_detail FROM code_file_facts")) as cursor:
        rows: list[tuple[str, str, str, str]] = cursor.fetchall()
    changed = [(verdict.value, verdict.source, verdict.detail, path)
               for path, role, source, detail in rows
               if (verdict := classify_role(path, hints)) != Verdict(role, source, detail)]
    _ = connection.executemany(
        "UPDATE code_file_facts SET role = ?, role_source = ?, role_detail = ? WHERE path = ?",
        changed)
    return len(changed)


def missing_facts(connection: sqlite3.Connection) -> frozenset[str]:
    """Indexed files saved before revision 0024: they are read once more."""
    with closing(connection.execute(
        """SELECT path FROM code_files WHERE path NOT IN (SELECT path FROM code_file_facts)""",
    )) as cursor:
        rows: list[tuple[str]] = cursor.fetchall()
    return frozenset(str(row[0]) for row in rows)


def _record(connection: sqlite3.Connection, path: str, change: str, digest: str,
            previous: str) -> None:
    _ = connection.execute(
        """INSERT INTO code_changes (path, change, detected_at_ms, body_hash, previous_hash)
        VALUES (?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET
        change = CASE WHEN code_changes.change = 'added' AND excluded.change = 'modified'
            THEN 'added' ELSE excluded.change END,
        detected_at_ms = excluded.detected_at_ms, body_hash = excluded.body_hash""",
        (path, change, time.time_ns() // 1_000_000, digest, previous))


def _baseline_hash(connection: sqlite3.Connection, path: str) -> str | None:
    with closing(connection.execute(
        "SELECT body_hash FROM code_baselines WHERE path = ?", (path,))) as cursor:
        row: tuple[object] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return None if row is None else str(row[0])


def _forget(connection: sqlite3.Connection, path: str) -> None:
    """The file is back to its base: it is no longer a change."""
    _ = connection.execute("DELETE FROM code_changes WHERE path = ?", (path,))
    _ = connection.execute("DELETE FROM code_baselines WHERE path = ?", (path,))


def _keep(connection: sqlite3.Connection, path: str, digest: str, text: str) -> None:
    size = len(text.encode("utf-8", "replace"))
    _ = connection.execute(
        "INSERT OR REPLACE INTO code_baselines VALUES (?, ?, ?, ?, ?)",
        (path, digest, text, size, time.time_ns() // 1_000_000))
    with closing(connection.execute("SELECT COALESCE(SUM(size), 0) FROM code_baselines")) as cur:
        total = int(cur.fetchone()[0])  # pyright: ignore[reportAny]
    while total > BASELINE_LIMIT:
        with closing(connection.execute(
            "SELECT path, size FROM code_baselines ORDER BY saved_at_ms LIMIT 1")) as cursor:
            oldest: tuple[str, int] | None = cursor.fetchone()  # pyright: ignore[reportAny]
        if oldest is None:
            break
        _ = connection.execute("DELETE FROM code_baselines WHERE path = ?", (oldest[0],))
        total -= int(oldest[1])
