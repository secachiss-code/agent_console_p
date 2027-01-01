"""One daemon per data folder: the folder of the settings database owns ``projects/``.

The lock is an exclusive, non-blocking ``flock`` on a permanent file in the
canonical folder, so a second daemon on another port, or one that reaches the
same folder through a symbolic link, stops before it opens any database or
binds a port. The operating system drops the lock with the descriptor, after a
normal exit and after a crash alike.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from types import TracebackType
from typing import Self, final

from infrastructure.persistence.private_files import private_folder

LOCK_NAME = ".aconsole-daemon.lock"


def data_dir(settings_path: Path) -> Path:
    """The canonical parent of the settings database."""
    return settings_path.expanduser().resolve().parent


@final
class DataDirLock:
    def __init__(self, descriptor: int, path: Path) -> None:
        self._descriptor = descriptor
        self.path = path

    @classmethod
    def take(cls, settings_path: Path) -> DataDirLock | None:
        """The held lock, or ``None`` when another process holds it."""
        folder = data_dir(settings_path)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / LOCK_NAME
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(descriptor)
            return None
        except BaseException:
            os.close(descriptor)
            raise
        private_folder(folder / "projects")
        return cls(descriptor, path)

    def release(self) -> None:
        if self._descriptor >= 0:
            os.close(self._descriptor)
            self._descriptor = -1

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None,
                 trace: TracebackType | None) -> None:
        self.release()


__all__ = ["LOCK_NAME", "DataDirLock", "data_dir"]
