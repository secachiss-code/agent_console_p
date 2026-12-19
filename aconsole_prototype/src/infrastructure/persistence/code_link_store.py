"""What files import and declare, and the edges that follow from it.

An edge needs both files, and each may change alone. The imports and the
declared modules are saved with their file; the edges are drawn after all files
of a pass are in place, so the order of the files does not matter.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Collection, Sequence
from contextlib import closing

from application.context.python_symbol_parser import ParseResult
from infrastructure.persistence.code_index_store import CodeSymbol, import_projection, pick_symbol
from infrastructure.persistence.code_link_dto import SavedImport, SavedLinks

LINKED = ("python", "rust", "csharp")
_IMPORTS = "SELECT symbol_id, file_path, specifier, hint, target_path FROM code_imports"
_IMPORTS_BY_FILE = (
    "SELECT symbol_id, file_path, specifier, hint, target_path FROM code_imports"
    " WHERE file_path IN (SELECT value FROM json_each(?))")
_IMPORTS_BY_TARGET = (
    "SELECT symbol_id, file_path, specifier, hint, target_path FROM code_imports"
    " WHERE target_path IN (SELECT value FROM json_each(?))")
_IMPORTS_BY_LANGUAGE = (
    "SELECT symbol_id, file_path, specifier, hint, target_path FROM code_imports"
    " WHERE file_path IN (SELECT path FROM code_files WHERE language = ?)")


def declarations(connection: sqlite3.Connection, path: str) -> frozenset[object] | None:
    """Modules of ``path``, or ``None`` for a file that is not in the index."""
    with closing(connection.execute(
        "SELECT 1 FROM code_files WHERE path = ?", (path,))) as cursor:
        if not cursor.fetchall():
            return None
    with closing(connection.execute(
        "SELECT namespace, external FROM code_namespaces WHERE file_path = ?", (path,),
    )) as cursor:
        rows: list[object] = cursor.fetchall()
    return frozenset(rows)


def save_links(
    connection: sqlite3.Connection, path: str, language: str, parsed: ParseResult,
) -> None:
    """Replace the imports and modules of a file whose symbols have just been saved."""
    connection.execute("DELETE FROM code_imports WHERE file_path = ?", (path,)).close()
    connection.execute("DELETE FROM code_namespaces WHERE file_path = ?", (path,)).close()
    if language not in LINKED:
        return
    symbols, _ = import_projection(path, language, parsed.imports)
    connection.executemany(
        "INSERT INTO code_imports VALUES (?, ?, ?, ?, NULL)",
        [(symbol.symbol_id, path, item.specifier, item.resolved_path)
         for symbol, item in zip(symbols, parsed.imports, strict=True)]).close()
    named = {item.specifier.replace("::", ".") for item in parsed.imports}
    connection.executemany(
        "INSERT OR IGNORE INTO code_namespaces VALUES (?, ?, ?)",
        [(path, name, int(language == "rust" and name in named))
         for name in parsed.namespaces]).close()


def load_links(
    connection: sqlite3.Connection, changed: Collection[str] | None, languages: Collection[str],
) -> SavedLinks:
    """Imports in or to ``changed`` files and all of ``languages``; ``None`` means every one."""
    queries: list[tuple[str, tuple[str, ...]]] = []
    if changed is None:
        queries.append((_IMPORTS, ()))
    else:
        paths = json.dumps(sorted(changed))
        queries += [(_IMPORTS_BY_FILE, (paths,)), (_IMPORTS_BY_TARGET, (paths,))]
        queries += [(_IMPORTS_BY_LANGUAGE, (language,))
                    for language in sorted(languages)]
    found: dict[str, SavedImport] = {}
    for query, parameters in queries:
        with closing(connection.execute(query, parameters)) as cursor:
            rows: list[tuple[str, str, str, str | None, str | None]] = cursor.fetchall()
        found.update((row[0], SavedImport(*row)) for row in rows)
    suffixes = {item.path.rpartition(".")[2] for item in found.values()}
    return SavedLinks(tuple(found.values()), {
        language: _modules(connection, language)
        for language, suffix in (("rust", "rs"), ("csharp", "cs")) if suffix in suffixes})


def _modules(
    connection: sqlite3.Connection, language: str,
) -> dict[str, tuple[tuple[str, bool], ...]]:
    with closing(connection.execute(
        """SELECT path, namespace, external FROM code_files
        LEFT JOIN code_namespaces ON file_path = path WHERE language = ?
        ORDER BY path, namespace""", (language,),
    )) as cursor:
        rows: list[tuple[str, str | None, int | None]] = cursor.fetchall()
    files: dict[str, list[tuple[str, bool]]] = {}
    for path, namespace, external in rows:
        declared = files.setdefault(path, [])
        if namespace is not None:
            declared.append((namespace, external == 1))
    return {path: tuple(declared) for path, declared in files.items()}


def link(
    connection: sqlite3.Connection, symbol_id: str, target: str | None,
    ends: dict[str, str | None],
) -> None:
    """Point one import at ``target``. ``ends`` remembers the symbol that stands for a file."""
    connection.execute(
        "UPDATE code_imports SET target_path = ?1 WHERE symbol_id = ?2 AND target_path IS NOT ?1",
        (target, symbol_id)).close()
    if target is not None and target not in ends:
        ends[target] = _end(connection, target)
    end = None if target is None else ends[target]
    with closing(connection.execute(
        "SELECT dst_symbol_id FROM code_edges WHERE src_symbol_id = ? AND kind = 'imports'",
        (symbol_id,),
    )) as cursor:
        rows: list[tuple[str]] = cursor.fetchall()
    if [row[0] for row in rows] == ([] if end is None else [end]):
        return
    connection.execute("DELETE FROM code_edges WHERE src_symbol_id = ? AND kind = 'imports'",
                       (symbol_id,)).close()
    if end is not None:
        connection.execute("INSERT INTO code_edges VALUES (?, ?, 'imports')",
                           (symbol_id, end)).close()


def _end(connection: sqlite3.Connection, path: str) -> str | None:
    with closing(connection.execute(
        "SELECT symbol_id, name, kind, line_start FROM code_symbols WHERE file_path = ?", (path,),
    )) as cursor:
        rows: list[tuple[str, str, str, int]] = cursor.fetchall()
    symbols: Sequence[CodeSymbol] = [
        CodeSymbol(symbol_id=ident, file_path=path, name=name, kind=kind, line_start=line)
        for ident, name, kind, line in rows]
    return pick_symbol(symbols, path) if symbols else None
