"""Measure the functions of one file with the parser of its language."""

from __future__ import annotations

from domain.analysis.code_facts_dto import FileMetrics
from infrastructure.index.python_complexity import python_metrics
from infrastructure.index.tree_complexity import tree_metrics

_TREES = {".ts": "typescript", ".tsx": "tsx", ".rs": "rust", ".cs": "csharp"}


def file_metrics(path: str, source: bytes) -> FileMetrics:
    """``unsupported`` when no parser measures the language of ``path``."""
    if path.endswith((".py", ".pyi")):
        return python_metrics(source.decode("utf-8", "replace"))
    suffix = path[path.rfind("."):] if "." in path else ""
    kind = _TREES.get(suffix)
    if kind is None:
        return FileMetrics("unsupported")
    return tree_metrics(kind, source)
