"""Replace one file's code-index projection inside one transaction.

A :class:`FileIndex` is the schema-facing form of one parsed source file. It
names the stable project-relative ``path`` (the ``code_files`` identity), the
line-ranged declarations, the confirmed symbol edges, both hashes, and the
searchable snippet. :func:`replace_file` owns a savepoint and replaces exactly
that file's symbols, outgoing edges, hashes, and FTS row while leaving other
files untouched.

The parser records from I02-I05 are accepted as-is: a symbol may carry either
schema names (``symbol_id``/``file_path``/``line_start``) or parser names
(``id``/``path``/``start_line``). Imports are projected as synthetic ``import``
symbols, so a resolved file dependency becomes a normal ``imports`` edge
between two ``code_symbols`` rows. An endpoint that cannot be confirmed inside
the project never becomes an edge.

A syntax diagnostic is a successful no-op: the previous generation survives.
Any exception after the first write, including a failure injected after the
symbols and before FTS, rolls the whole savepoint back, so the target file and
its search row stay in their previous generation.
"""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import cast, final

from application.use_cases.search_code_index import (
    CodeSearchHit as ApplicationCodeSearchHit,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

_EDGE_KINDS: frozenset[str] = frozenset({"imports", "calls", "inherits", "project_ref"})
_LANGUAGE_BY_SUFFIX: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".cs": "csharp",
    ".rs": "rust",
    ".ts": "typescript",
    ".tsx": "typescript",
}
_PREFIX_BY_LANGUAGE: dict[str, str] = {
    "python": "py",
    "csharp": "cs",
    "rust": "rs",
    "typescript": "ts",
}
_SAVEPOINT = "code_index_replace"

# Public aliases keep the card's vocabulary and schema vocabulary aligned.
type SymbolLike = object
type EdgeLike = object


@dataclass(frozen=True, slots=True)
class CodeSymbol:
    """One ``code_symbols`` row, with parser-compatible alias fields.

    Callers may fill either the schema fields or the parser field names. The
    normalizer prefers a non-empty schema value and then falls back to its
    parser alias, which keeps I02-I05 results usable without an adapter.
    """

    symbol_id: str = ""
    file_path: str = ""
    name: str = ""
    kind: str = "declaration"
    line_start: int = 0
    line_end: int = 0
    id: str = ""
    path: str = ""
    qualname: str = ""
    signature: str = ""
    start_byte: int = 0
    end_byte: int = 0
    start_line: int = 0
    end_line: int = 0


@dataclass(frozen=True, slots=True)
class CodeEdge:
    """One ``code_edges`` row, with parser/graph-compatible aliases."""

    src_symbol_id: str = ""
    dst_symbol_id: str = ""
    kind: str = "imports"
    source: str = ""
    target: str = ""
    src: str = ""
    dst: str = ""


@dataclass(frozen=True, slots=True)
class FileIndex:
    """The complete, schema-facing replacement for one source file.

    ``symbols`` may contain :class:`CodeSymbol` records or raw parser symbols.
    ``edges`` may contain :class:`CodeEdge`, ``(src, dst)``, ``(src, dst,
    kind)``, or graph-like ``source``/``target`` records. ``imports`` is
    optional: when supplied, each import becomes a synthetic ``import`` symbol
    and a confirmed ``imports`` edge to a symbol in its resolved file.
    """

    path: str
    symbols: tuple[SymbolLike, ...] = ()
    edges: tuple[EdgeLike, ...] = ()
    body_hash: str = ""
    language: str = ""
    interface_hash: str = ""
    content_snippet: str | None = None
    content: str | bytes | None = None
    source: str | bytes | None = None
    loc: int | None = None
    complexity_cc: float = 0.0
    last_indexed_epoch_ms: int | None = None
    diagnostics: tuple[object, ...] = ()
    imports: tuple[object, ...] = ()
    valid: bool = True

    @property
    def is_valid(self) -> bool:
        """Whether this revision may replace the previous file generation."""
        return self.valid and not self.diagnostics

    @property
    def file_path(self) -> str:
        """Schema alias for the stable file identity."""
        return self.path

    @property
    def file_id(self) -> str:
        """The stable file ID is the canonical project-relative path."""
        return self.path

    @classmethod
    def from_parse(
        cls,
        path: str,
        parsed: object,
        *,
        language: str = "",
        source: str | bytes | None = None,
        body_hash: str = "",
        interface_hash: str = "",
        content_snippet: str | None = None,
        loc: int | None = None,
        complexity_cc: float = 0.0,
        last_indexed_epoch_ms: int | None = None,
        edges: Sequence[EdgeLike] = (),
    ) -> FileIndex:
        """Build a file generation from one I02-I05 ``ParseResult``."""
        symbols = _sequence(_rawField(parsed, "symbols"))
        imports = _sequence(_rawField(parsed, "imports"))
        diagnostics = _sequence(_rawField(parsed, "diagnostics"))
        return cls(
            path=path,
            symbols=symbols,
            edges=tuple(edges),
            body_hash=body_hash,
            language=language,
            interface_hash=interface_hash,
            content_snippet=content_snippet,
            source=source,
            loc=loc,
            complexity_cc=complexity_cc,
            last_indexed_epoch_ms=last_indexed_epoch_ms,
            diagnostics=diagnostics,
            imports=imports,
            valid=not diagnostics,
        )


def replace_file(
    connection: sqlite3.Connection,
    project_id: str,
    parsed: FileIndex,
) -> None:
    """Replace one file generation in ``connection`` atomically.

    The caller may already own a writer transaction. In that case the function
    uses a savepoint and leaves commit/rollback to the writer. Without an open
    transaction it starts ``BEGIN IMMEDIATE`` and commits on success.
    ``project_id`` selects the already-open project database; the database has
    one file identity space, so the stable file ID is the canonical path.
    """
    _check_project(project_id)
    if not parsed.is_valid:
        return
    path = _canonical_path(parsed.path)
    with _atomic(connection):
        _replace(connection, path, parsed)


def replace_file_index(
    connection: sqlite3.Connection,
    project_id: str,
    path: str | FileIndex,
    symbols: Sequence[SymbolLike] = (),
    edges: Sequence[EdgeLike] = (),
    body_hash: str = "",
    *,
    language: str = "",
    interface_hash: str = "",
    content_snippet: str | None = None,
    content: str | bytes | None = None,
    source: str | bytes | None = None,
    loc: int | None = None,
    complexity_cc: float = 0.0,
    last_indexed_epoch_ms: int | None = None,
    diagnostics: Sequence[object] = (),
    imports: Sequence[object] = (),
    valid: bool = True,
    **extra: object,
) -> None:
    """Card-compatible adapter for ``uow.replace_file_index(...)``.

    ``extra`` accepts the common spelling aliases ``body``/``text`` for
    content and ``snippet`` for ``content_snippet``.
    """
    if isinstance(path, FileIndex):
        replace_file(connection, project_id, path)
        return
    if content_snippet is None and "snippet" in extra:
        content_snippet = _as_text(extra.pop("snippet"))
    if content is None:
        content = _as_bytes_or_text(extra.pop("body", extra.pop("text", None)))
    replace_file(
        connection,
        project_id,
        FileIndex(
            path=path,
            symbols=tuple(symbols),
            edges=tuple(edges),
            body_hash=body_hash,
            language=language,
            interface_hash=interface_hash,
            content_snippet=content_snippet,
            content=content,
            source=source,
            loc=loc,
            complexity_cc=complexity_cc,
            last_indexed_epoch_ms=last_indexed_epoch_ms,
            diagnostics=tuple(diagnostics),
            imports=tuple(imports),
            valid=valid,
        ),
    )


def remove_file(
    connection: sqlite3.Connection,
    project_id: str,
    path: str,
) -> None:
    """Drop one file's FTS row and graph rows in the same boundary."""
    _check_project(project_id)
    canonical = _canonical_path(path)
    with _atomic(connection):
        _ = _delete_fts(connection, canonical)
        _execute(connection, "DELETE FROM code_files WHERE path = ?", (canonical,))


def delete_file(
    connection: sqlite3.Connection,
    project_id: str,
    path: str,
) -> None:
    """Alias for :func:`remove_file`."""
    remove_file(connection, project_id, path)


@dataclass(frozen=True, slots=True)
class CodeSearchHit:
    """One bounded FTS match for the I23 search use case."""

    path: str
    content_snippet: str
    rank: float
    symbol_id: str = ""
    project_id: str = ""


_SEARCH_SQL = " ".join(
    (
        "SELECT path, content_snippet, bm25(files_fts) AS rank,",
        "COALESCE((SELECT symbol_id FROM code_symbols",
        "WHERE file_path = files_fts.path",
        "ORDER BY line_start, symbol_id LIMIT 1), '') AS symbol_id",
        "FROM files_fts",
        "WHERE files_fts MATCH ?",
        "AND path IN (SELECT path FROM code_files)",
        "ORDER BY rank, path, symbol_id LIMIT ?",
    )
)


def search_files(
    connection: sqlite3.Connection,
    project_id: str,
    query: str,
    *,
    limit: int = 100,
) -> tuple[CodeSearchHit, ...]:
    """Return bounded, project-filtered FTS matches, never more than 100 rows.

    The MATCH expression is one bound parameter. Only paths that still have a
    confirmed ``code_files`` row participate, so the project filter applies
    before ``LIMIT``. Ordering is total: rank, path, then the stable symbol id.
    A malformed MATCH is translated into a validation error without echoing
    the driver text or the raw query.
    """
    _check_project(project_id)
    expression = query.strip()
    if not expression:
        raise ValueError("code index query must not be empty")
    if limit < 1:
        raise ValueError("code index limit must be positive")
    try:
        rows = _all_rows(
            connection,
            _SEARCH_SQL,
            (expression, min(limit, 100)),
        )
    except sqlite3.Error as error:
        raise _search_error(project_id, error) from error
    return tuple(
        CodeSearchHit(
            path=str(row[0]),
            content_snippet=str(row[1]),
            rank=float(cast(float, row[2])),
            symbol_id=str(row[3]),
            project_id=project_id,
        )
        for row in rows
    )


def _search_error(project_id: str, error: sqlite3.Error) -> AconsoleError:
    """Translate a driver failure without echoing the query or raw message."""
    message = str(error).lower()
    malformed = (
        "fts5:" in message
        or "unterminated string" in message
        or "unknown special query" in message
        or "syntax error" in message
    )
    if malformed:
        return AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="Code index query is malformed",
            hint="Pass a valid full-text expression",
            details={"kind": "invalid_fts_query", "project_id": project_id},
        )
    return AconsoleError(
        code=ErrorCode.CODEGRAPH_PARSE_ERROR,
        category=ErrorCategory.INFRA,
        message="Code index search failed",
        retryable=True,
        hint="Retry the search; the index was not modified",
        details={"kind": "code_index_search_error", "project_id": project_id},
    )


@final
class CodeIndexStore:
    """A project-bound facade with the same transaction semantics."""

    def __init__(self, connection: sqlite3.Connection, project_id: str) -> None:
        _check_project(project_id)
        self._connection = connection
        self._project_id = project_id

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection

    @property
    def project_id(self) -> str:
        return self._project_id

    def replace_file(self, parsed: FileIndex) -> None:
        replace_file(self._connection, self._project_id, parsed)

    def replace_file_index(
        self,
        path: str | FileIndex,
        symbols: Sequence[SymbolLike] = (),
        edges: Sequence[EdgeLike] = (),
        body_hash: str = "",
        *,
        language: str = "",
        interface_hash: str = "",
        content_snippet: str | None = None,
        content: str | bytes | None = None,
        source: str | bytes | None = None,
        loc: int | None = None,
        complexity_cc: float = 0.0,
        last_indexed_epoch_ms: int | None = None,
        diagnostics: Sequence[object] = (),
        imports: Sequence[object] = (),
        valid: bool = True,
    ) -> None:
        replace_file_index(
            self._connection,
            self._project_id,
            path,
            symbols,
            edges,
            body_hash,
            language=language,
            interface_hash=interface_hash,
            content_snippet=content_snippet,
            content=content,
            source=source,
            loc=loc,
            complexity_cc=complexity_cc,
            last_indexed_epoch_ms=last_indexed_epoch_ms,
            diagnostics=diagnostics,
            imports=imports,
            valid=valid,
        )

    def remove_file(self, path: str) -> None:
        remove_file(self._connection, self._project_id, path)

    def delete_file(self, path: str) -> None:
        delete_file(self._connection, self._project_id, path)

    def search(self, query: str, *, limit: int = 100) -> tuple[CodeSearchHit, ...]:
        return search_files(self._connection, self._project_id, query, limit=limit)


@final
class ProjectCodeIndex:
    """Project-scoped I23 gateway over one confirmed ``state.db`` connection.

    ``search`` accepts the project id from the application boundary and refuses
    a different one before touching SQL. The returned records use the
    application DTO, so the use case never depends on this module.
    """

    def __init__(self, connection: sqlite3.Connection, project_id: str) -> None:
        _check_project(project_id)
        self._connection = connection
        self._project_id = project_id

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection

    @property
    def project_id(self) -> str:
        return self._project_id

    def search(
        self,
        project_id: str,
        query: str,
        *,
        limit: int = 100,
    ) -> tuple[ApplicationCodeSearchHit, ...]:
        """Return only this project's hits for ``query``."""
        if project_id != self._project_id:
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message=f"code index for {self._project_id} cannot read {project_id}",
                details={"check": "project", "project_id": project_id},
            )
        return tuple(
            ApplicationCodeSearchHit(
                path=hit.path,
                content_snippet=hit.content_snippet,
                rank=hit.rank,
                symbol_id=hit.symbol_id,
                project_id=hit.project_id,
            )
            for hit in search_files(
                self._connection,
                self._project_id,
                query,
                limit=limit,
            )
        )


def _replace(connection: sqlite3.Connection, path: str, parsed: FileIndex) -> None:
    """Write every projection of ``path``; the caller holds the savepoint."""
    language = _language(path, parsed.language)
    symbols = _normalise_symbols(path, parsed.symbols)
    import_symbols, import_edges = _import_projection(
        path,
        language,
        parsed.imports,
    )
    symbols.extend(import_symbols)
    edges = _normalise_edges(
        connection,
        path,
        symbols,
        (*parsed.edges, *import_edges),
    )
    body_hash = _body_hash(parsed)
    snippet = _searchable_text(parsed)
    stamp = parsed.last_indexed_epoch_ms
    if stamp is None:
        stamp = time.time_ns() // 1_000_000
    loc = parsed.loc if parsed.loc is not None else _line_count(snippet)

    known = _one_row(connection, "SELECT 1 FROM code_files WHERE path = ?", (path,)) is not None
    _upsert_file(
        connection,
        path,
        language=language,
        interface_hash=parsed.interface_hash,
        body_hash=body_hash,
        loc=loc,
        complexity_cc=float(parsed.complexity_cc),
        last_indexed_epoch_ms=int(stamp),
    )
    _replace_symbols_and_edges(connection, path, symbols, edges)
    _replace_fts(connection, path, snippet, known=known)


def _replace_symbols_and_edges(
    connection: sqlite3.Connection,
    path: str,
    symbols: Sequence[CodeSymbol],
    edges: Sequence[CodeEdge],
) -> None:
    old_rows = _all_rows(
        connection,
        "SELECT symbol_id, name FROM code_symbols WHERE file_path = ?",
        (path,),
    )
    old_ids = {str(row[0]) for row in old_rows}
    old_names = {str(row[0]): str(row[1]) for row in old_rows}
    new_ids = {symbol.symbol_id for symbol in symbols}
    _reject_foreign_ids(connection, path, new_ids)

    for symbol in symbols:
        _execute(
            connection,
            " ".join(
                (
                    "INSERT INTO code_symbols (",
                    "symbol_id, file_path, name, kind, line_start, line_end)",
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    "ON CONFLICT(symbol_id) DO UPDATE SET",
                    "file_path = excluded.file_path, name = excluded.name,",
                    "kind = excluded.kind, line_start = excluded.line_start,",
                    "line_end = excluded.line_end",
                )
            ),
            (
                symbol.symbol_id,
                symbol.file_path,
                symbol.name,
                symbol.kind,
                symbol.line_start,
                symbol.line_end,
            ),
        )

    _remap_incoming_edges(connection, old_ids, old_names, symbols)
    _delete_edges_with_source(connection, old_ids)

    stale = tuple(sorted(old_ids - new_ids))
    if stale:
        placeholders = _placeholders(len(stale))
        _execute(
            connection,
            f"DELETE FROM code_symbols WHERE symbol_id IN ({placeholders})",
            stale,
        )

    for edge in edges:
        _execute(
            connection,
            " ".join(
                (
                    "INSERT OR IGNORE INTO code_edges",
                    "(src_symbol_id, dst_symbol_id, kind) VALUES (?, ?, ?)",
                )
            ),
            (edge.src_symbol_id, edge.dst_symbol_id, edge.kind),
        )


def _remap_incoming_edges(
    connection: sqlite3.Connection,
    old_ids: set[str],
    old_names: Mapping[str, str],
    symbols: Sequence[CodeSymbol],
) -> None:
    """Keep dependents attached when a surviving name receives a new ID."""
    if not old_ids:
        return
    new_by_name: dict[str, str] = {}
    for symbol in symbols:
        _ = new_by_name.setdefault(symbol.name, symbol.symbol_id)
    placeholders = _placeholders(len(old_ids))
    rows = _all_rows(
        connection,
        " ".join(
            (
                "SELECT src_symbol_id, dst_symbol_id, kind FROM code_edges",
                f"WHERE dst_symbol_id IN ({placeholders})",
                f"AND src_symbol_id NOT IN ({placeholders})",
            )
        ),
        (*sorted(old_ids), *sorted(old_ids)),
    )
    for source, target, kind in rows:
        target_id = str(target)
        replacement = new_by_name.get(old_names.get(target_id, ""))
        if replacement is None or replacement == target_id:
            continue
        _execute(
            connection,
            " ".join(
                (
                    "INSERT OR IGNORE INTO code_edges",
                    "(src_symbol_id, dst_symbol_id, kind) VALUES (?, ?, ?)",
                )
            ),
            (str(source), replacement, str(kind)),
        )
        _execute(
            connection,
            " ".join(
                (
                    "DELETE FROM code_edges",
                    "WHERE src_symbol_id = ? AND dst_symbol_id = ? AND kind = ?",
                )
            ),
            (str(source), target_id, str(kind)),
        )


def _delete_edges_with_source(
    connection: sqlite3.Connection,
    old_ids: set[str],
) -> None:
    if not old_ids:
        return
    placeholders = _placeholders(len(old_ids))
    _execute(
        connection,
        f"DELETE FROM code_edges WHERE src_symbol_id IN ({placeholders})",
        tuple(sorted(old_ids)),
    )


def _reject_foreign_ids(
    connection: sqlite3.Connection,
    path: str,
    new_ids: set[str],
) -> None:
    if not new_ids:
        return
    placeholders = _placeholders(len(new_ids))
    rows = _all_rows(
        connection,
        " ".join(
            (
                "SELECT symbol_id, file_path FROM code_symbols",
                f"WHERE symbol_id IN ({placeholders})",
            )
        ),
        tuple(sorted(new_ids)),
    )
    for symbol_id, file_path in rows:
        if str(file_path) != path:
            raise ValueError(f"code symbol {symbol_id!r} already belongs to {file_path!r}")


def _normalise_symbols(
    path: str,
    raw_symbols: Sequence[SymbolLike],
) -> list[CodeSymbol]:
    symbols: list[CodeSymbol] = []
    seen: set[str] = set()
    for raw in raw_symbols:
        symbol_id = _as_text(_value(raw, "symbol_id", "id"))
        if not symbol_id:
            raise ValueError(f"code symbol in {path!r} has no id")
        file_path = _as_text(_value(raw, "file_path", "path")) or path
        if file_path != path:
            raise ValueError(f"code symbol {symbol_id!r} belongs to {file_path!r}, not {path!r}")
        name = _as_text(_value(raw, "name", "qualname")) or symbol_id
        kind = _as_text(_value(raw, "kind")) or "declaration"
        line_start = _line_value(raw, "line_start", "start_line", default=1)
        line_end = _line_value(
            raw,
            "line_end",
            "end_line",
            default=line_start,
        )
        line_end = max(line_start, line_end)
        if symbol_id in seen:
            raise ValueError(f"code symbol {symbol_id!r} is duplicated")
        seen.add(symbol_id)
        symbols.append(
            CodeSymbol(
                symbol_id=symbol_id,
                file_path=path,
                name=name,
                kind=kind,
                line_start=line_start,
                line_end=line_end,
                qualname=_as_text(_value(raw, "qualname")),
                signature=_as_text(_value(raw, "signature")),
                start_byte=_as_int(_value(raw, "start_byte"), default=0, minimum=0),
                end_byte=_as_int(_value(raw, "end_byte"), default=0, minimum=0),
            )
        )
    return symbols


def _import_projection(
    path: str,
    language: str,
    imports: Sequence[object],
) -> tuple[list[CodeSymbol], list[CodeEdge]]:
    """Project imports to synthetic symbols plus confirmed file edges."""
    prefix = _PREFIX_BY_LANGUAGE.get(language, "code")
    symbols: list[CodeSymbol] = []
    edges: list[CodeEdge] = []
    seen: set[str] = set()
    for raw in imports:
        name = _as_text(_value(raw, "name", "alias", "specifier")) or "import"
        line = _as_int(_value(raw, "line"), default=1, minimum=1)
        base = f"{prefix}:{path}:import:{name}:{line}"
        symbol_id = base
        suffix = 2
        while symbol_id in seen:
            symbol_id = f"{base}#{suffix}"
            suffix += 1
        seen.add(symbol_id)
        symbols.append(
            CodeSymbol(
                symbol_id=symbol_id,
                file_path=path,
                name=name,
                kind="import",
                line_start=line,
                line_end=line,
                qualname=name,
            )
        )
        resolved = _as_text(_value(raw, "resolved_path"))
        if resolved:
            edges.append(
                CodeEdge(
                    src_symbol_id=symbol_id,
                    dst_symbol_id=resolved,
                    kind="imports",
                )
            )
    return symbols, edges


def _normalise_edges(
    connection: sqlite3.Connection,
    path: str,
    symbols: Sequence[CodeSymbol],
    raw_edges: Sequence[EdgeLike],
) -> list[CodeEdge]:
    declared = {symbol.symbol_id for symbol in symbols}
    by_name: dict[str, list[str]] = {}
    for symbol in symbols:
        by_name.setdefault(symbol.name, []).append(symbol.symbol_id)
    symbol_path_cache: dict[str, str | None] = {}
    file_cache: dict[str, bool] = {}
    target_cache: dict[str, tuple[CodeSymbol, ...]] = {}

    def symbols_at(target_path: str) -> tuple[CodeSymbol, ...]:
        if target_path == path:
            return tuple(symbols)
        found = target_cache.get(target_path)
        if found is None:
            found = tuple(
                CodeSymbol(
                    symbol_id=str(row[0]),
                    file_path=target_path,
                    name=str(row[1]),
                    kind=str(row[2]),
                    line_start=int(cast(int, row[3])),
                    line_end=int(cast(int, row[4])),
                )
                for row in _all_rows(
                    connection,
                    " ".join(
                        (
                            "SELECT symbol_id, name, kind, line_start, line_end",
                            "FROM code_symbols WHERE file_path = ?",
                            "ORDER BY line_start, symbol_id",
                        )
                    ),
                    (target_path,),
                )
            )
            target_cache[target_path] = found
        return found

    def symbol_file(symbol_id: str) -> str | None:
        if symbol_id not in symbol_path_cache:
            row = _one_row(
                connection,
                "SELECT file_path FROM code_symbols WHERE symbol_id = ?",
                (symbol_id,),
            )
            symbol_path_cache[symbol_id] = None if row is None else str(row[0])
        return symbol_path_cache[symbol_id]

    def is_file(candidate: str) -> bool:
        if candidate == path:
            return True
        if candidate not in file_cache:
            row = _one_row(
                connection,
                "SELECT 1 FROM code_files WHERE path = ?",
                (candidate,),
            )
            file_cache[candidate] = row is not None
        return file_cache[candidate]

    def resolve(endpoint: object) -> str | None:
        value = _as_text(endpoint)
        if not value:
            return None
        if value in declared:
            return value
        owner = symbol_file(value)
        if owner is not None:
            if owner == path:
                return None
            return value
        if is_file(value):
            candidates = symbols_at(value)
            if candidates:
                return _pick_symbol(candidates, value)
        candidates = by_name.get(value)
        if candidates:
            return sorted(candidates)[0]
        return None

    result: list[CodeEdge] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in raw_edges:
        source, target, kind = _edge_parts(raw)
        kind = _as_text(kind).lower()
        if kind not in _EDGE_KINDS:
            raise ValueError(f"code edge kind {kind!r} is not in the schema")
        src = resolve(source)
        dst = resolve(target)
        if src is None or dst is None:
            continue
        key = (src, dst, kind)
        if key in seen:
            continue
        seen.add(key)
        result.append(CodeEdge(src_symbol_id=src, dst_symbol_id=dst, kind=kind))
    return result


def _edge_parts(raw: EdgeLike) -> tuple[object, object, object]:
    if isinstance(raw, (tuple, list)):
        items = cast("Sequence[object]", raw)
        if len(items) == 2:
            return items[0], items[1], "imports"
        if len(items) == 3:
            return items[0], items[1], items[2]
        raise ValueError("code edge tuple must have two or three items")
    source = _value(raw, "src_symbol_id", "source", "src")
    target = _value(raw, "dst_symbol_id", "target", "dst")
    kind = _value(raw, "kind", default="imports")
    if source is None or target is None:
        raise ValueError("code edge needs both endpoints")
    return source, target, kind


def _pick_symbol(symbols: Sequence[CodeSymbol], endpoint: str) -> str:
    """Choose the declaration a file-level endpoint denotes, deterministically."""
    stem = PurePosixPath(endpoint).stem
    ordered = sorted(
        symbols,
        key=lambda symbol: (
            symbol.kind == "import",
            symbol.name not in {endpoint, stem},
            symbol.line_start,
            symbol.symbol_id,
        ),
    )
    return ordered[0].symbol_id


def _upsert_file(
    connection: sqlite3.Connection,
    path: str,
    *,
    language: str,
    interface_hash: str,
    body_hash: str,
    loc: int,
    complexity_cc: float,
    last_indexed_epoch_ms: int,
) -> None:
    _execute(
        connection,
        " ".join(
            (
                "INSERT INTO code_files (",
                "path, language, interface_hash, body_hash, loc, complexity_cc,",
                "last_indexed_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
                "ON CONFLICT(path) DO UPDATE SET",
                "language = excluded.language,",
                "interface_hash = excluded.interface_hash,",
                "body_hash = excluded.body_hash, loc = excluded.loc,",
                "complexity_cc = excluded.complexity_cc,",
                "last_indexed_epoch_ms = excluded.last_indexed_epoch_ms",
            )
        ),
        (
            path,
            language,
            interface_hash,
            body_hash,
            loc,
            complexity_cc,
            last_indexed_epoch_ms,
        ),
    )


def _replace_fts(
    connection: sqlite3.Connection, path: str, snippet: str, *, known: bool,
) -> None:
    """Replace the file's FTS document while preserving its stable rowid.

    A file without a ``code_files`` row has no document yet, so none is looked for.
    """
    rows = _delete_fts(connection, path) if known else ()
    _execute(
        connection,
        "INSERT INTO files_fts (rowid, path, content_snippet) VALUES (?, ?, ?)",
        (rows[0] if rows else None, path, snippet),
    )


def _delete_fts(connection: sqlite3.Connection, path: str) -> tuple[int, ...]:
    """Delete the documents of ``path`` and return their row ids.

    FTS5 has no index on the column value: a plain ``path = ?`` reads the text of
    the whole project. The phrase finds the candidates through the token index.
    """
    sql = "SELECT rowid FROM files_fts WHERE path = ?"
    parameters: tuple[str, ...] = (path,)
    if any(character.isalnum() for character in path):
        phrase = path.replace('"', '""')
        sql, parameters = f"{sql} AND files_fts MATCH ?", (path, f'path : "{phrase}"')
    found = _all_rows(connection, f"{sql} ORDER BY rowid", parameters)
    rows = tuple(int(cast(int, row[0])) for row in found)
    for rowid in rows:
        _execute(connection, "DELETE FROM files_fts WHERE rowid = ?", (rowid,))
    return rows


@contextmanager
def _atomic(connection: sqlite3.Connection) -> Generator[None]:
    """Use a savepoint, owning the outer transaction only when necessary."""
    owned = not connection.in_transaction
    if owned:
        _execute(connection, "BEGIN IMMEDIATE")
    _execute(connection, f"SAVEPOINT {_SAVEPOINT}")
    released = False
    try:
        yield
    except BaseException:
        if connection.in_transaction:
            try:
                _execute(connection, f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
                _execute(connection, f"RELEASE SAVEPOINT {_SAVEPOINT}")
                released = True
            except sqlite3.Error:
                pass
            if owned and connection.in_transaction:
                _execute(connection, "ROLLBACK")
        raise
    else:
        if not released:
            _execute(connection, f"RELEASE SAVEPOINT {_SAVEPOINT}")
        if owned and connection.in_transaction:
            _execute(connection, "COMMIT")


def _body_hash(parsed: FileIndex) -> str:
    if parsed.body_hash:
        return parsed.body_hash
    source = _source_bytes(parsed)
    if source is None:
        return ""
    return hashlib.sha256(source).hexdigest()


def _source_bytes(parsed: FileIndex) -> bytes | None:
    for value in (parsed.source, parsed.content):
        if value is None:
            continue
        return value.encode("utf-8") if isinstance(value, str) else bytes(value)
    return None


def _searchable_text(parsed: FileIndex) -> str:
    for value in (parsed.content_snippet, parsed.content, parsed.source):
        if value is None:
            continue
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return str(value)
    return ""


def _line_count(text: str) -> int:
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _language(path: str, requested: str) -> str:
    if requested:
        return requested
    return _LANGUAGE_BY_SUFFIX.get(PurePosixPath(path).suffix.lower(), "text")


def _canonical_path(path: str) -> str:
    if not path:
        raise ValueError("code index path must be non-empty text")
    if path.startswith(("/", "\\", "~")) or "\\" in path:
        raise ValueError(f"code index path {path!r} is not project-relative")
    parts = PurePosixPath(path).parts
    if any(part in {"", ".", ".."} for part in parts):
        raise ValueError(f"code index path {path!r} is not canonical")
    if PurePosixPath(path).is_absolute():
        raise ValueError(f"code index path {path!r} is not project-relative")
    return PurePosixPath(path).as_posix()


def _check_project(project_id: str) -> None:
    if not project_id:
        raise ValueError("project id must be non-empty text")


def _one_row(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> tuple[object, ...] | None:
    cursor = connection.execute(sql, tuple(parameters))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if raw is None:
        return None
    if not isinstance(raw, tuple):
        raise sqlite3.IntegrityError("code index query did not return a row tuple")
    return cast("tuple[object, ...]", raw)


def _all_rows(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> list[tuple[object, ...]]:
    cursor = connection.execute(sql, tuple(parameters))
    rows: list[tuple[object, ...]] = []
    try:
        while True:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
            if raw is None:
                return rows
            if not isinstance(raw, tuple):
                raise sqlite3.IntegrityError("code index query did not return row tuples")
            rows.append(cast("tuple[object, ...]", raw))
    finally:
        cursor.close()


def _execute(
    connection: sqlite3.Connection,
    sql: str,
    parameters: Sequence[object] = (),
) -> None:
    connection.execute(sql, tuple(parameters)).close()


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))


def _rawField(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        return cast("Mapping[str, object]", value).get(name)
    return getattr(value, name, None)


def _value(value: object, *names: str, default: object = None) -> object:
    for name in names:
        found = _rawField(value, name)
        if found is not None and found != "":
            return found
    return default


def _sequence(value: object) -> tuple[object, ...]:
    if value is None:
        return ()
    if isinstance(value, tuple):
        return cast("tuple[object, ...]", value)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return tuple(value)
    return (value,)


def _as_text(value: object) -> str:
    return "" if value is None else str(value)


def _as_bytes_or_text(value: object) -> str | bytes | None:
    if value is None or isinstance(value, (str, bytes)):
        return value
    return str(value)


def _as_int(value: object, *, default: int, minimum: int) -> int:
    if value is None or value == "":
        return default
    try:
        parsed = int(str(value))
    except (TypeError, ValueError) as error:
        raise ValueError(f"code index integer field {value!r} is invalid") from error
    return max(minimum, parsed)


def _line_value(
    value: object,
    schema_name: str,
    parser_name: str,
    *,
    default: int,
) -> int:
    """Read a 1-based line, falling back from a schema alias to a parser alias."""
    for name in (schema_name, parser_name):
        found = _rawField(value, name)
        if found is None or found == "":
            continue
        parsed = _as_int(found, default=default, minimum=0)
        if parsed >= 1:
            return parsed
    return default


__all__ = [
    "CodeEdge",
    "CodeIndexStore",
    "CodeSearchHit",
    "CodeSymbol",
    "FileIndex",
    "ProjectCodeIndex",
    "SymbolLike",
    "EdgeLike",
    "delete_file",
    "remove_file",
    "replace_file",
    "replace_file_index",
    "search_files",
]
