"""Reads for «Код → Обзор»: the project map, the most complex functions, one file."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

_MAP_LIMIT = 4000
ROLE_FILTERS = ("source", "test", "ci", "all")


def code_map(connection: sqlite3.Connection, role: str) -> dict[str, object]:
    """Files of ``role`` (``all`` for every role) with their size, language and role.

    Languages and roles are counted over the whole project, so the legend and the
    filter show shares even when the map is filtered.
    """
    where, args = ("", ()) if role == "all" else ("WHERE role = ?", (role,))
    files = _rows(connection, f"""SELECT path, language, role, lines, metrics
        FROM code_file_facts {where} ORDER BY lines DESC, path LIMIT {_MAP_LIMIT}""", args)
    total = _rows(connection, f"""SELECT COUNT(*) AS files, COALESCE(SUM(lines), 0) AS lines
        FROM code_file_facts {where}""", args)[0]
    return {
        "role": role, "files": files, "total": total,
        "shown": len(files),
        "languages": _rows(connection, f"""SELECT language, COUNT(*) AS files,
            COALESCE(SUM(lines), 0) AS lines FROM code_file_facts {where}
            GROUP BY language ORDER BY lines DESC""", args),
        "roles": _rows(connection, """SELECT role, COUNT(*) AS files,
            COALESCE(SUM(lines), 0) AS lines FROM code_file_facts GROUP BY role
            ORDER BY lines DESC"""),
        "coverage": _rows(connection, f"""SELECT metrics, COUNT(*) AS files
            FROM code_file_facts {where} GROUP BY metrics""", args),
        "complex": top_functions(connection, role),
        "symbols": _rows(connection, f"""SELECT kind, COUNT(*) AS count FROM code_symbols
            WHERE kind != 'import' AND file_path IN (SELECT path FROM code_file_facts {where})
            GROUP BY kind ORDER BY count DESC""", args),
        "recent": _rows(connection, f"""SELECT changes.path, changes.change, changes.detected_at_ms
            FROM code_changes AS changes LEFT JOIN code_file_facts USING (path)
            {where.replace("role", "COALESCE(code_file_facts.role, '')")}
            ORDER BY changes.detected_at_ms DESC LIMIT 10""", args),
    }


def top_functions(
    connection: sqlite3.Connection, role: str, limit: int = 12,
) -> tuple[dict[str, object], ...]:
    where = "" if role == "all" else "AND facts.role = ?"
    args = () if role == "all" else (role,)
    return _rows(connection, f"""SELECT fn.path, fn.qualname, fn.name, fn.line_start,
        fn.line_end, fn.complexity, fn.points FROM code_functions AS fn
        JOIN code_file_facts AS facts USING (path)
        WHERE fn.test = 0 {where} ORDER BY fn.complexity DESC, fn.path LIMIT {limit}""", args)


def file_detail(connection: sqlite3.Connection, path: str) -> dict[str, object] | None:
    """Facts, functions with their branch points, and the indexed text of ``path``."""
    facts = _rows(connection, "SELECT * FROM code_file_facts WHERE path = ?", (path,))
    if not facts:
        return None
    functions = [{**row, "points": json.loads(str(row["points"]))} for row in _rows(
        connection, """SELECT qualname, name, line_start, line_end, complexity, points, test
        FROM code_functions WHERE path = ? ORDER BY line_start""", (path,))]
    text = _rows(connection, "SELECT content_snippet AS text FROM files_fts WHERE path = ?",
                 (path,))
    state = _rows(connection, "SELECT state, error FROM file_inventory WHERE path = ?", (path,))
    override = _rows(connection, "SELECT pattern, role FROM code_role_overrides")
    return {
        **facts[0], "functions": functions, "text": text[0]["text"] if text else "",
        "state": state[0] if state else None,
        "overrides": [row for row in override
                      if row["pattern"] == path or path.startswith(str(row["pattern"]))
                      and str(row["pattern"]).endswith("/")],
    }


def path_hits(
    connection: sqlite3.Connection, project_id: str, query: str, limit: int = 20,
) -> tuple[dict[str, object], ...]:
    """Files whose path holds ``query``: a search finds files as well as lines."""
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = _rows(connection, r"""SELECT path, language, role FROM code_file_facts
        WHERE path LIKE ? ESCAPE '\' ORDER BY length(path), path LIMIT ?""",
                 (f"%{escaped}%", limit))
    return tuple({"project_id": project_id, "path": row["path"], "line": 1,
                  "content_snippet": f"Файл · {row['language'] or 'язык не определён'}",
                  "symbol_name": ""} for row in rows)


def roles_by_path(connection: sqlite3.Connection) -> dict[str, str]:
    return {str(row["path"]): str(row["role"])
            for row in _rows(connection, "SELECT path, role FROM code_file_facts")}


def _rows(
    connection: sqlite3.Connection, query: str, args: tuple[object, ...] = (),
) -> tuple[dict[str, object], ...]:
    with closing(connection.execute(query, args)) as cursor:
        names = [column[0] for column in cursor.description]
        rows: list[tuple[object, ...]] = cursor.fetchall()
    return tuple(dict(zip(names, row, strict=True)) for row in rows)
