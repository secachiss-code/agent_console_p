"""Extensions of the whole daemon: catalog, packages, worker and run slots."""

from __future__ import annotations

import asyncio
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import final

import msgspec

from application.interfaces.outbound.extension_store_protocol import ICatalog
from application.use_cases.manage_extensions import ManageExtensions
from bootstrap.app_config import AppConfig
from bootstrap.settings_lease import SettingsLease
from contracts.extension_dto import CatalogRelease, ExtensionManifest
from infrastructure.extensions.bundled_catalog import BundledCatalog
from infrastructure.extensions.catalog_client import CatalogClient
from infrastructure.extensions.extension_runner import ExtensionRunner
from infrastructure.extensions.manifest_reader import compatible, valid_setting, version_key
from infrastructure.extensions.package_storage import PackageStorage
from infrastructure.extensions.worker_runtime import system_runtime
from infrastructure.index.parse_pool import ParsePool
from infrastructure.persistence.extension_registry_store import ExtensionRegistryStore
from infrastructure.runtime.runtime_profile import RuntimeProfile

_DAEMON_RUNS = 4


@final
class ExtensionServices:
    """``runtime`` is the worker of the deployment; without it the local system serves."""

    def __init__(
        self, config: AppConfig, settings: SettingsLease, runtime: RuntimeProfile | None = None,
    ) -> None:
        base = config.settings_path.parent if config.settings_path is not None else (
            Path(tempfile.gettempdir()) / f"aconsole-{os.getuid()}")
        self._folder = base / "extensions"
        self._runtime = runtime
        self.slots = asyncio.Semaphore(_DAEMON_RUNS)
        self.parsing = ParsePool()
        """Reads and parses files for the indexes of all projects."""
        self.registry = ExtensionRegistryStore(lambda: settings.connection)
        self._storage = PackageStorage(self._folder)
        catalog: ICatalog | None = None
        bundled = config.bundled_extensions_dir
        if config.catalog_url and config.catalog_root is not None:
            catalog = CatalogClient(
                config.catalog_url, config.catalog_root, self._folder / "catalog")
        elif bundled is not None:
            catalog = BundledCatalog(bundled)
        else:
            resources = Path(__file__).with_name("starter_extensions")
            if resources.is_dir():
                catalog = BundledCatalog(resources)
        self.catalog_bundled = isinstance(catalog, BundledCatalog)
        self.manage = ManageExtensions(
            catalog, self._storage, self.registry, compatible=_fits, version=version_key,
            accepts=valid_setting, encode=_canonical)
        self._listeners: list[Callable[[], None]] = []
        self.manage.changed = self._tell

    @property
    def folder(self) -> Path:
        """Where the installed packages, their worker and the catalog cache live."""
        return self._folder

    def listen(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener`` after every change; the result ends the subscription."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    def runner(self, root: Path, environment: Path | None = None) -> ExtensionRunner:
        """``environment``: the project whose virtual environment a check reads, by default
        ``root``."""
        return ExtensionRunner(root, self._storage, self._worker, self._manifest, environment)

    def upgrade_bundled(self) -> None:
        """Packages of this build replace older installed versions on their own.

        A newer build brings fixed analyzers; without this a project kept running
        the version installed first. Enabled checks and their settings stay."""
        if not self.catalog_bundled:
            return
        for extension_id, installed in self.registry.installed().items():
            newest = self.manage.newest(extension_id)
            if newest is not None and (version_key(newest.manifest.version)
                                       > version_key(installed.manifest.version)):
                self.manage.install(extension_id)

    def obstacle(self) -> str:
        """Why no extension can run here, or an empty text."""
        try:
            _ = self._worker()
        except Exception as error:  # noqa: BLE001 - shown on the page
            return str(getattr(error, "message", error))
        return ""

    async def close(self) -> None:
        await self.manage.close()
        self.parsing.close()

    def _worker(self) -> RuntimeProfile:
        return self._runtime or system_runtime(self._folder / "worker")

    def _manifest(self, sha256: str) -> ExtensionManifest | None:
        return next((item.manifest for item in self.registry.installed().values()
                     if item.package_sha256 == sha256), None)

    def _tell(self) -> None:
        for listener in tuple(self._listeners):
            listener()


def _fits(release: CatalogRelease) -> bool:
    return compatible(release.manifest)


def _canonical(values: dict[str, str | int | bool]) -> str:
    return msgspec.json.encode(values, order="sorted").decode()
