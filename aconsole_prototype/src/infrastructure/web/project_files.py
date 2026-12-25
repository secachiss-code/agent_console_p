"""Read files of a project for a web model: text as text, anything else as it is.

What is read leaves the computer, so secrets are refused whatever the model
asks, and keys inside an allowed text are blanked before any line is cut out.
"""

from __future__ import annotations

import codecs
import mimetypes
import os
from pathlib import Path, PurePosixPath
from typing import Final, NamedTuple

from application.context.secret_redactor import redact_export
from domain.policies.approval_paths import is_secret
from infrastructure.index.project_root import ProjectRoot
from infrastructure.index.tree_walk import EXCLUDED

MAX_FILE: Final = 10 * 1024 * 1024
_MAX_TEXT = 200_000
_LINES = 600
_LISTED = 400
_CLOSED = frozenset((".git", ".aconsole"))


class Found(NamedTuple):
    text: str
    name: str = ""
    mime: str = ""
    data: bytes = b""
    """Set for a file that goes as it is."""


def read_file(root: Path, asked: str, start: int, end: int) -> Found:
    path = _allowed(asked)
    data = ProjectRoot(root).read(path, MAX_FILE)
    if len(data) > MAX_FILE:
        raise ValueError("Файл больше 10 МБ: он не передаётся.")
    text = _text(data)
    if text is None:
        name = PurePosixPath(path).name
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return Found(f"Файл {path} приложен к этому сообщению ({mime}, {len(data)} байт).",
                     name, mime, data)
    lines = redact_export((text,), ()).fields[0].splitlines()
    first = max(1, start)
    last = min(len(lines), end or first + _LINES - 1, first + _LINES - 1)
    body = "\n".join(f"{number}: {lines[number - 1]}" for number in range(first, last + 1))
    cut = " (прочитано начало большого файла)" if len(data) > _MAX_TEXT else ""
    return Found(f"{path}, строки {first}–{last} из {len(lines)}{cut}\n{body}")


def list_files(root: Path, asked: str) -> str:
    """Every kind of file, pictures too: the code index knows the texts only."""
    folder = _allowed(asked) if asked.strip("/. ") else ""
    base = root.resolve(strict=True)
    top = (base / folder).resolve(strict=True)
    if not top.is_relative_to(base):
        raise ValueError("Путь ведёт за пределы проекта.")
    if top.is_file():
        return folder
    found: list[str] = []
    for place, folders, names in os.walk(top, followlinks=False):
        folders[:] = sorted(name for name in folders if name not in EXCLUDED)
        for name in sorted(names):
            path = (Path(place) / name).relative_to(base).as_posix()
            if is_secret(path):
                continue
            if len(found) == _LISTED:
                return "\n".join((*found, "…(есть ещё файлы: сузьте путь)"))
            found.append(path)
    return "\n".join(found) or "Файлов нет."


def _allowed(asked: str) -> str:
    path = PurePosixPath(asked.strip().removeprefix("./").strip("/")).as_posix()
    parts = path.split("/")
    if path in ("", ".") or ".." in parts:
        raise ValueError("Укажите путь внутри проекта.")
    if is_secret(path) or is_secret(path.lower()) or _CLOSED.intersection(parts):
        raise ValueError("Файл с секретами или служебный: AConsole его не передаёт.")
    return path


def _text(data: bytes) -> str | None:
    """The beginning of a text in UTF-8, or ``None`` for any other content."""
    if b"\0" in data:
        return None
    try:
        # The decoder is not told that this is the end: a cut may split a letter.
        return codecs.getincrementaldecoder("utf-8")().decode(
            data[:_MAX_TEXT], final=len(data) <= _MAX_TEXT)
    except UnicodeDecodeError:
        return None
