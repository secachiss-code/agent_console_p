"""Changes the index has seen, and the local comparison of a project without Git.

The order is the time a new content was detected: an equal reindex keeps it.
The base of a local comparison is the text saved before the first change since
the project was indexed; when it is missing, the reason is given instead.
"""

from __future__ import annotations

import difflib
import sqlite3
from contextlib import closing

from infrastructure.persistence.stored_text_store import keeps_text, stored_text

_LIMIT = 300
_PATCH_LIMIT = 256_000
_NO_TEXT = "Текст не хранится: это файл данных больше 64 КБ."
_NO_BASE = ("Исходная версия не сохранена: файл изменился до первой индексации "
            + "или база превысила лимит 100 МиБ.")


def recent_changes(connection: sqlite3.Connection, limit: int = _LIMIT) -> list[dict[str, object]]:
    with closing(connection.execute(
        f"""SELECT changes.path, changes.change, changes.detected_at_ms,
        COALESCE(facts.role, ''), COALESCE(facts.language, ''),
        EXISTS (SELECT 1 FROM code_baselines WHERE code_baselines.path = changes.path)
        FROM code_changes AS changes LEFT JOIN code_file_facts AS facts USING (path)
        ORDER BY changes.detected_at_ms DESC, changes.path LIMIT {int(limit)}""",
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    found: list[dict[str, object]] = []
    for path, change, at_ms, role, kind, base in rows:
        found.append({"path": path, "status": {"added": "A", "modified": "M",
                                                "removed": "D"}.get(str(change), "M"),
                      "detected_at_ms": at_ms, "role": role, "language": kind,
                      "has_base": bool(base)})
    return found


def local_patch(connection: sqlite3.Connection, path: str) -> dict[str, object]:
    """A unified diff of the saved base against the indexed text of ``path``."""
    base = _one(connection, "SELECT text FROM code_baselines WHERE path = ?", path)
    current = stored_text(connection, path)
    change = _one(connection, "SELECT change FROM code_changes WHERE path = ?", path)
    if change == "added":
        base = ""
    size = _one(connection, "SELECT size FROM file_inventory WHERE path = ?", path)
    if change != "removed" and size is not None and not keeps_text(path, int(size)):
        return {"path": path, "diff": "", "note": _NO_TEXT}
    if base is None:
        return {"path": path, "diff": "", "note": _NO_BASE}
    lines = difflib.unified_diff(
        base.splitlines(keepends=True), (current or "").splitlines(keepends=True),
        fromfile=f"a/{path}" if change != "added" else "/dev/null",
        tofile=f"b/{path}" if change != "removed" else "/dev/null")
    text = f"diff --git a/{path} b/{path}\n" + "".join(
        line if line.endswith("\n") else line + "\n" for line in lines)
    return {"path": path, "diff": text[:_PATCH_LIMIT], "truncated": len(text) > _PATCH_LIMIT,
            "note": ""}


def _one(connection: sqlite3.Connection, query: str, path: str) -> str | None:
    with closing(connection.execute(query, (path,))) as cursor:
        row: tuple[object] | None = cursor.fetchone()  # pyright: ignore[reportAny]
    return None if row is None or row[0] is None else str(row[0])
