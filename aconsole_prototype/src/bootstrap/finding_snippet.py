"""The lines around a finding, and whether they are the lines the analyzer saw."""

from __future__ import annotations

import hashlib
from pathlib import Path

from contracts.finding_group_dto import Snippet, SnippetQuery
from infrastructure.index.project_root import ProjectRoot

_MAX_AROUND = 40
_MAX_LINE = 400
_MAX_BYTES = 4 * 1024 * 1024


def read_snippet(
    root: Path, path: str, query: SnippetQuery, record: tuple[str, str] | None,
) -> Snippet:
    """``record``: the digest and state of the file in the index.

    A line is marked only when the bytes on disk are the bytes of the index
    (and of the asked digest): otherwise the finding may point elsewhere.
    """
    if record is None:
        return Snippet(path=path, state="missing", reason="Файла нет в индексе проекта")
    indexed, state = record
    if state in ("unreadable", "too_large"):
        return Snippet(path=path, state="unread", reason="Индекс не смог прочитать этот файл")
    try:
        with open(ProjectRoot(root).open(path), "rb") as stream:
            data = stream.read(_MAX_BYTES + 1)
    except OSError:
        return Snippet(path=path, state="missing", reason="Файл удалён или недоступен")
    if len(data) > _MAX_BYTES:
        return Snippet(path=path, state="unread", reason="Файл слишком большой для фрагмента")
    digest = hashlib.sha256(data).hexdigest()
    lines = data.decode("utf-8", "replace").splitlines()
    if not 1 <= query.line <= max(1, len(lines)):
        return Snippet(path=path, state="range", digest=digest,
                       reason=f"В файле {len(lines)} строк, строки {query.line} нет")
    around = max(0, min(query.around, _MAX_AROUND))
    first = max(1, query.line - around)
    shown = lines[first - 1:query.line + around]
    cut = any(len(line) > _MAX_LINE for line in shown)
    same = digest == indexed and query.digest in ("", digest)
    return Snippet(
        path=path, state="ok" if same else "changed", first_line=first, digest=digest,
        lines=tuple(line[:_MAX_LINE] for line in shown), target=query.line if same else 0,
        truncated=cut, reason="" if same else
        "Файл изменился после проверки: строка замечания могла сместиться")
