"""The signed extension catalog, read through The Update Framework.

``tuf`` checks signatures, expiry, versions, sizes and hashes starting from the
root of trust shipped with AConsole. Installing always needs current metadata;
the last verified list stays readable offline. The calls block: run them on a
worker thread.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import final
from urllib.parse import urlsplit

import msgspec
from tuf.api.exceptions import DownloadError, RepositoryError
from tuf.ngclient import Updater

from contracts.extension_dto import CatalogIndex, CatalogRelease
from infrastructure.extensions.extension_error import refused
from infrastructure.extensions.manifest_reader import check_manifest

INDEX = "catalog.json"
_MAX_PACKAGE = 256 * 1024 * 1024
_INDEX = msgspec.json.Decoder(CatalogIndex)
_LOOPBACK = frozenset(("127.0.0.1", "localhost", "::1"))


@final
class CatalogClient:
    """``url`` holds ``metadata/`` and ``targets/``; ``trusted_root`` is a ``root.json``."""

    def __init__(self, url: str, trusted_root: Path, cache: Path) -> None:
        parts = urlsplit(url)
        if parts.scheme != "https" and not (
                parts.scheme == "http" and parts.hostname in _LOOPBACK):
            raise refused("The catalog address must use HTTPS")
        self._url = url.rstrip("/")
        self._root = trusted_root
        self._metadata = cache / "metadata"
        self._targets = cache / "targets"
        self._lock = threading.Lock()

    def cached(self) -> tuple[CatalogIndex, int] | None:
        """The last verified list and when it was received (ms)."""
        path = self._targets / INDEX
        try:
            return _INDEX.decode(path.read_bytes()), int(path.stat().st_mtime * 1000)
        except (OSError, msgspec.DecodeError, msgspec.ValidationError):
            return None

    def refresh(self) -> CatalogIndex:
        with self._lock:
            return self._index(self._updater())

    def download(self, release: CatalogRelease) -> Path:
        """Fetch one package listed in metadata that is valid now."""
        with self._lock:
            updater = self._updater()
            if release not in self._index(updater).releases:
                raise refused("The catalog no longer offers this version",
                              "Refresh the catalog and choose another version")
            return self._fetch(updater, release.target)

    def _updater(self) -> Updater:
        for folder in (self._metadata, self._targets):
            folder.mkdir(parents=True, exist_ok=True)
        try:
            updater = Updater(
                str(self._metadata), f"{self._url}/metadata/", str(self._targets),
                f"{self._url}/targets/", bootstrap=self._root.read_bytes())
            updater.refresh()
        except DownloadError as error:
            raise refused(f"The catalog is unreachable: {error}",
                          "Check the connection and try again") from error
        except (RepositoryError, OSError) as error:
            raise refused(f"The catalog metadata cannot be trusted: {error}") from error
        return updater

    def _index(self, updater: Updater) -> CatalogIndex:
        path = self._fetch(updater, INDEX)
        try:
            index = _INDEX.decode(path.read_bytes())
        except (msgspec.DecodeError, msgspec.ValidationError) as error:
            raise refused(f"The catalog list is invalid: {error}") from error
        if index.format != 1:
            raise refused("This catalog needs a newer AConsole")
        for release in index.releases:
            check_manifest(release.manifest)
        return index

    def _fetch(self, updater: Updater, name: str) -> Path:
        try:
            info = updater.get_targetinfo(name)
            if info is None or info.length > _MAX_PACKAGE:
                raise refused(f"The catalog does not offer {name}")
            path = self._targets / name.replace("/", "_")
            if updater.find_cached_target(info, str(path)) is None:
                _ = updater.download_target(info, str(path))
        except DownloadError as error:
            raise refused(f"Download of {name} failed: {error}", "Try again") from error
        except RepositoryError as error:
            raise refused(f"{name} does not match the signed catalog: {error}") from error
        if name == INDEX:
            path.touch()
        return path
