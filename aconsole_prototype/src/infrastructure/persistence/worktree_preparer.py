"""Prepare the directory reserved for one H23 session.

H23 owns registration, not a Git checkout. The directory is a deterministic
workspace keyed by the reserved session id; a later adapter can replace this
class with a real worktree creator without changing the use case. Preparation
is idempotent and cleanup removes only the path for that session id.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import final


@final
class DirectoryWorktreePreparer:
    """Create and remove one session directory before the row is published."""

    async def prepare(self, path: Path) -> None:
        """Create ``path`` and its parents; an existing directory is accepted."""
        await asyncio.to_thread(path.mkdir, parents=True, exist_ok=True)

    async def cleanup(self, path: Path) -> None:
        """Remove only the partial workspace owned by this session id."""
        await asyncio.to_thread(_remove, path)


def _remove(path: Path) -> None:
    if path.is_dir():
        shutil.rmtree(path, ignore_errors=True)
        return
    try:
        path.unlink()
    except FileNotFoundError:
        return


__all__ = ["DirectoryWorktreePreparer"]
