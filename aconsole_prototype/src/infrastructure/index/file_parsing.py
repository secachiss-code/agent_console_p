"""Read changed files once and parse exactly the bytes that were hashed."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from pathlib import Path

from application.context.python_symbol_parser import ParseResult, parse_python
from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from infrastructure.index.csharp_symbol_parser import parse_csharp
from infrastructure.index.csharp_symbol_parser import resolve_local_imports as resolve_cs
from infrastructure.index.file_scanner import TEXT_LANGUAGES
from infrastructure.index.rust_symbol_parser import parse_rust
from infrastructure.index.rust_symbol_parser import resolve_local_imports as resolve_rs
from infrastructure.index.tree_walk import TreeEntry
from infrastructure.index.typescript_symbol_parser import parse_typescript
from infrastructure.persistence.code_index_store import FileIndex

_LANGUAGES = {".py": "python", ".rs": "rust", ".ts": "typescript", ".tsx": "typescript",
              ".cs": "csharp"}


@dataclass(frozen=True, slots=True)
class ReadFile:
    """A file whose record changed; ``index`` is absent when nothing new was parsed."""

    record: FileRecord
    index: FileIndex | None = None


@dataclass(frozen=True, slots=True)
class _Parsed:
    record: FileRecord
    source: bytes
    result: ParseResult


def read_changed(
    root: Path, entries: Mapping[str, TreeEntry], known: Mapping[str, FileRecord],
    paths: Sequence[str], workers: int, budget: AbstractContextManager[object] | None = None,
) -> list[ReadFile]:
    """Return only the files whose bytes or state differ from ``known``.

    ``budget`` limits the threads that read and parse in the whole daemon.
    """
    shared = nullcontext() if budget is None else budget

    def read(path: str) -> _Parsed | FileRecord | None:
        with shared:
            return _read(root, path, entries[path], known.get(path))

    with ThreadPoolExecutor(workers, thread_name_prefix="index") as pool:
        results = list(pool.map(read, paths))
    parsed = {item.record.path: item.result for item in results if isinstance(item, _Parsed)}
    resolved = {**parsed,
                **resolve_rs({path: item for path, item in parsed.items()
                              if path.endswith(".rs")}),
                **resolve_cs({path: item for path, item in parsed.items()
                              if path.endswith(".cs")})}
    changed: list[ReadFile] = []
    for item in results:
        if isinstance(item, FileRecord):
            changed.append(ReadFile(item))
        elif item is not None:
            path = item.record.path
            changed.append(ReadFile(item.record, FileIndex.from_parse(
                path, resolved[path], language=language(path), source=item.source,
                content_snippet=item.source.decode("utf-8", "replace"),
                body_hash=item.record.digest)))
    return changed


def language(path: str) -> str:
    suffix = Path(path).suffix
    return _LANGUAGES.get(suffix) or TEXT_LANGUAGES.get(suffix.lower(), "")


def _read(
    root: Path, path: str, entry: TreeEntry, known: FileRecord | None,
) -> _Parsed | FileRecord | None:
    record = FileRecord(path, "", entry.size, entry.problem or FileState.UNREADABLE)
    if entry.problem is None:
        try:
            source = (root / path).read_bytes()
        except OSError as error:
            record = FileRecord(path, "", entry.size, FileState.UNREADABLE,
                                error.strerror or "read error")
        else:
            digest = hashlib.sha256(source).hexdigest()
            if known is not None and known.digest == digest:
                return None
            result = _parse(path, source)
            if not result.is_valid:
                return FileRecord(path, digest, len(source), FileState.SYNTAX_ERROR,
                                  "The file has a syntax error")
            state = FileState.PARSED if Path(path).suffix in _LANGUAGES else FileState.TEXT
            return _Parsed(FileRecord(path, digest, len(source), state), source, result)
    return None if record == known else record


def _parse(path: str, source: bytes) -> ParseResult:
    if path.endswith(".py"):
        return parse_python(path, source.decode("utf-8", "replace"))
    if path.endswith(".rs"):
        return parse_rust(path, source)
    if path.endswith((".ts", ".tsx")):
        return parse_typescript(path, source)
    if path.endswith(".cs"):
        return parse_csharp(path, source)
    return ParseResult(path, (), (), ())
