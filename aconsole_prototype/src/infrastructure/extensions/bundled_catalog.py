"""Catalog and archives distributed with one AConsole build."""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import final

import msgspec

from contracts.extension_dto import CatalogIndex, CatalogRelease
from core.errors.aconsole_error import AconsoleError
from infrastructure.extensions.bundle_index import BundleIndex
from infrastructure.extensions.extension_error import refused
from infrastructure.extensions.manifest_reader import check_manifest


@final
class BundledCatalog:
    def __init__(self, folder: Path) -> None:
        self._folder = folder

    def cached(self) -> tuple[CatalogIndex, int] | None:
        try:
            index = self._index()
            return index.catalog, self._index_path.stat().st_mtime_ns // 1_000_000
        except (AconsoleError, OSError, ValueError):
            return None

    def refresh(self) -> CatalogIndex:
        try:
            return self._index().catalog
        except (AconsoleError, OSError, ValueError) as error:
            raise refused(
                "Не удалось прочитать каталог расширений из сборки",
                "Пересоберите или переустановите AConsole",
            ) from error

    def download(self, release: CatalogRelease) -> Path:
        """Return a verified temporary copy. The installer owns and removes it."""
        archive: Path | None = None
        try:
            index = self._index()
            if release not in index.catalog.releases:
                raise ValueError("the release is missing from the bundle")
            with ((self._folder / release.target).open("rb") as source,
                  tempfile.NamedTemporaryFile(prefix="aconsole-extension-", delete=False) as tmp):
                archive = Path(tmp.name)
                shutil.copyfileobj(source, tmp)
            with archive.open("rb") as copied:
                digest = hashlib.file_digest(copied, "sha256").hexdigest()
            if digest != index.sha256[release.target]:
                raise ValueError("the archive checksum is incorrect")
        except (AconsoleError, OSError, ValueError) as error:
            if archive is not None:
                archive.unlink(missing_ok=True)
            raise refused(
                f"Пакет из сборки недоступен или повреждён: {release.target}",
                "Пересоберите или переустановите AConsole",
            ) from error
        return archive

    @property
    def _index_path(self) -> Path:
        return self._folder / "bundle.json"

    def _index(self) -> BundleIndex:
        index = msgspec.json.decode(self._index_path.read_bytes(), type=BundleIndex)
        if index.catalog.format != 1:
            raise ValueError("unsupported bundle format")
        for item in index.catalog.releases:
            name = item.target
            if (name != Path(name).name or not name.endswith(".zip") or "\\" in name
                    or name not in index.sha256):
                raise ValueError("invalid bundle target")
            check_manifest(item.manifest)
        return index
