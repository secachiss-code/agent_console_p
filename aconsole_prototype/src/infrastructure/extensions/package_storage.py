"""Installed package files, one folder per archive hash, outside every project."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections import Counter
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import final

from contracts.extension_dto import ExtensionManifest
from infrastructure.extensions.package_archive import unpack


@final
class PackageStorage:
    """``root`` belongs to AConsole. A package in use outlives its removal."""

    def __init__(self, root: Path) -> None:
        self._packages = root / "packages"
        self._users: Counter[str] = Counter()
        self._retired: set[str] = set()

    def path(self, sha256: str) -> Path:
        return self._packages / sha256

    def add(self, archive: Path) -> tuple[str, ExtensionManifest]:
        """Unpack beside the installed packages and publish the folder by a rename."""
        with archive.open("rb") as stream:
            sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
        self._packages.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=".new-", dir=self._packages))
        try:
            manifest = unpack(archive, staging)
            target = self.path(sha256)
            if not target.exists():
                _ = staging.rename(target)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
        self._retired.discard(sha256)
        return sha256, manifest

    @contextmanager
    def hold(self, sha256: str) -> Generator[Path]:
        """Keep the package on disk while a process runs it."""
        self._users[sha256] += 1
        try:
            yield self.path(sha256)
        finally:
            self._users[sha256] -= 1
            if sha256 in self._retired:
                self.retire(sha256)

    def retire(self, sha256: str) -> None:
        """Delete the package now, or when its last process ends."""
        if self._users[sha256] > 0:
            self._retired.add(sha256)
            return
        self._retired.discard(sha256)
        shutil.rmtree(self.path(sha256), ignore_errors=True)

    def sweep(self, active: Iterable[str]) -> None:
        """Remove what an earlier daemon left behind."""
        keep = set(active)
        if self._packages.is_dir():
            for folder in self._packages.iterdir():
                if folder.name not in keep:
                    shutil.rmtree(folder, ignore_errors=True)
