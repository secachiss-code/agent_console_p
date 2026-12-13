"""Open files of one project without ever leaving its folder.

The walk checks names, and the tree may change before a file is read. Every
component of the path is therefore opened relative to the folder before it and
links are refused, so the descriptor belongs to the project whatever happens to
the names. The type is checked on the open file, not on the path.
"""

from __future__ import annotations

import errno
import os
import stat
import weakref
from pathlib import Path, PurePosixPath
from typing import final

_FOLDER = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
_FILE = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC


@final
class ProjectRoot:
    """Holds the root descriptor until its last user is gone."""

    def __init__(self, root: Path) -> None:
        self._folder = os.open(root.resolve(strict=True), _FOLDER)
        _ = weakref.finalize(self, os.close, self._folder)

    def open(self, relative: str) -> int:
        """Return a descriptor of a regular file; the caller closes it."""
        *folders, name = PurePosixPath(relative).parts
        if relative.startswith("/") or ".." in (*folders, name):
            raise OSError(errno.EINVAL, "The path leaves the project")
        here = self._folder
        try:
            for folder in folders:
                deeper = os.open(folder, _FOLDER, dir_fd=here)
                self._leave(here)
                here = deeper
            found = os.open(name, _FILE, dir_fd=here)
        finally:
            self._leave(here)
        if not stat.S_ISREG(os.fstat(found).st_mode):
            os.close(found)
            raise OSError(errno.EINVAL, "Not a regular file")
        return found

    def read(self, relative: str, limit: int) -> bytes:
        """Read at most ``limit + 1`` bytes: a longer answer means a larger file."""
        with open(self.open(relative), "rb") as stream:
            return stream.read(limit + 1)

    def _leave(self, folder: int) -> None:
        if folder != self._folder:
            os.close(folder)
