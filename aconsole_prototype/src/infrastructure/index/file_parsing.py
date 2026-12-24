"""Read changed files once and parse exactly the bytes that were hashed."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from application.context.python_symbol_parser import ParseResult, parse_python
from domain.analysis.analysis_dto import FileRecord
from domain.analysis.analysis_enums import FileState
from domain.analysis.code_facts_dto import FileMetrics, Verdict
from infrastructure.index.csharp_symbol_parser import parse_csharp
from infrastructure.index.file_metrics import file_metrics
from infrastructure.index.language_detect import detect_language
from infrastructure.index.project_root import ProjectRoot
from infrastructure.index.rust_symbol_parser import parse_rust
from infrastructure.index.tree_walk import MAX_TEXT, TreeEntry
from infrastructure.index.typescript_symbol_parser import parse_typescript

_LANGUAGES = {".py": "python", ".rs": "rust", ".ts": "typescript", ".tsx": "typescript",
              ".cs": "csharp"}


@dataclass(frozen=True, slots=True)
class ParsedFile:
    """A file whose record changed; ``result`` is absent when nothing new was parsed."""

    record: FileRecord
    result: ParseResult | None = None
    text: str = ""
    language: Verdict | None = None
    """Set whenever the bytes were read; ``metrics`` too."""
    metrics: FileMetrics | None = None


def read_changed(
    root: ProjectRoot, entries: Mapping[str, TreeEntry], known: Mapping[str, FileRecord],
    paths: Sequence[str],
) -> list[ParsedFile]:
    """Return only the files whose bytes or state differ from ``known``."""
    found = (_read(root, path, entries[path], known.get(path)) for path in paths)
    return [item for item in found if item is not None]


def language(path: str) -> str:
    return detect_language(path).value


def _read(
    root: ProjectRoot, path: str, entry: TreeEntry, known: FileRecord | None,
) -> ParsedFile | None:
    record = FileRecord(path, "", entry.size, entry.problem or FileState.UNREADABLE)
    if entry.problem is None:
        try:
            source = root.read(path, MAX_TEXT)
        except OSError as error:
            record = FileRecord(path, "", entry.size, FileState.UNREADABLE,
                                error.strerror or "read error")
        else:
            if len(source) <= MAX_TEXT:
                return _parsed(path, source, known)
            record = FileRecord(path, "", len(source), FileState.TOO_LARGE)
    return None if record == known else ParsedFile(record)


def _parsed(path: str, source: bytes, known: FileRecord | None) -> ParsedFile | None:
    digest = hashlib.sha256(source).hexdigest()
    if known is not None and known.digest == digest:
        return None
    result = _parse(path, source)
    kind = detect_language(path, source[:200])
    if not result.is_valid:
        return ParsedFile(FileRecord(path, digest, len(source), FileState.SYNTAX_ERROR,
                                     "The file has a syntax error"),
                          language=kind, metrics=FileMetrics("syntax_error"))
    state = FileState.PARSED if Path(path).suffix in _LANGUAGES else FileState.TEXT
    return ParsedFile(FileRecord(path, digest, len(source), state), result,
                      source.decode("utf-8", "replace"), kind, file_metrics(path, source))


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
