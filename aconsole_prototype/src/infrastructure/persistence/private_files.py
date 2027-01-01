"""Close the data of AConsole to other users of the computer.

Sessions, questions and the text of the code lie in these files. The umask of
the process stays as it is: the agents inherit it for the files of a project.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

_COMPANIONS = ("-journal", "-wal", "-shm")


def private_database(path: Path) -> None:
    """Only the owner reads the database; SQLite gives new companions its mode."""
    for place in (path, *(path.with_name(path.name + suffix) for suffix in _COMPANIONS)):
        _narrow(place, 0o600)


def private_folder(path: Path) -> None:
    _narrow(path, 0o700)


def _narrow(path: Path, mode: int) -> None:
    try:
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            os.chmod(path, mode)
    except OSError:
        return  # Absent, or of another owner: starting matters more.


__all__ = ["private_database", "private_folder"]
