"""Files between the downloads of the browser, AConsole and the project."""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path, PurePosixPath

from domain.policies.approval_paths import is_secret
from infrastructure.index.project_root import ProjectRoot
from infrastructure.web.project_files import MAX_FILE

_CLOSED = frozenset((".git", ".aconsole"))


def read_download(path: str) -> bytes:
    """The browser names the file it has just saved; links and devices are refused."""
    if not Path(path).is_absolute():
        raise ValueError("Браузер не сообщил, где лежит файл.")
    if is_secret(path):
        raise ValueError("Файл похож на файл с секретами: AConsole его не берёт.")
    found = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
    with open(found, "rb") as stream:
        if not stat.S_ISREG(os.fstat(found).st_mode):
            raise ValueError("Это не обычный файл.")
        data = stream.read(MAX_FILE + 1)
    if not 0 < len(data) <= MAX_FILE:
        raise ValueError("Файл пустой или больше 10 МБ. Он остался в загрузках браузера.")
    return data


def save_to_project(root: Path, asked: str, data: bytes) -> str:
    """Write a new file; one that is there already is never replaced."""
    path = PurePosixPath(asked.strip().removeprefix("./"))
    if path.is_absolute() or not path.parts or ".." in path.parts or asked.strip().endswith("/"):
        raise ValueError("Укажите путь к файлу внутри проекта, например docs/отчёт.pdf.")
    if is_secret(path.as_posix().lower()) or _CLOSED.intersection(path.parts):
        raise ValueError("Сюда AConsole не пишет: служебная папка или файл с секретами.")
    try:
        ProjectRoot(root).create(path.as_posix(), data)
    except FileExistsError as error:
        raise ValueError(f"{path} уже есть. Укажите другое имя.") from error
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENOTDIR):
            raise ValueError("Путь идёт через ссылку или файл: укажите другую папку.") from error
        raise ValueError(f"Не удалось сохранить: {error.strerror}.") from error
    return path.as_posix()
