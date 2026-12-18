"""Install, update, remove and configure extensions on a person's request.

An operation runs as its own task: a closed browser tab does not stop it, and
its result is recorded for the card. A failed update leaves the active package
untouched, because the registry changes only after the new one is unpacked.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import final

from application.interfaces.outbound.extension_store_protocol import (
    ICatalog,
    IExtensionRegistry,
    InstalledExtension,
    IPackageStorage,
    OperationKind,
    ProjectCheck,
)
from contracts.extension_dto import CatalogRelease, CheckManifest, SettingField
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.analysis.analysis_dto import CheckSpec, EnabledCheck

_LOG = logging.getLogger(__name__)


@final
class ManageExtensions:
    """``changed`` runs after every change of packages, operations or checks."""

    def __init__(
        self, catalog: ICatalog | None, storage: IPackageStorage, registry: IExtensionRegistry,
        *, compatible: Callable[[CatalogRelease], bool],
        version: Callable[[str], tuple[int, ...]],
        accepts: Callable[[SettingField, object], bool],
        encode: Callable[[dict[str, str | int | bool]], str],
    ) -> None:
        self.catalog = catalog
        self.registry = registry
        self._storage = storage
        self._compatible = compatible
        self._version = version
        self._accepts = accepts
        self._encode = encode
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self.changed: Callable[[], None] = lambda: None
        registry.interrupt()
        storage.sweep(item.package_sha256 for item in registry.installed().values())

    def newest(self, extension_id: str) -> CatalogRelease | None:
        """The latest version this machine can run, from the last verified list."""
        cached = self.catalog.cached() if self.catalog is not None else None
        fitting = [item for item in (cached[0].releases if cached else ())
                   if item.manifest.id == extension_id and self._compatible(item)]
        return max(fitting, key=lambda item: self._version(item.manifest.version), default=None)

    async def refresh(self) -> None:
        _ = await asyncio.to_thread(self._source().refresh)
        self.changed()

    def install(self, extension_id: str) -> None:
        """Start installing or updating to the newest compatible version."""
        kind: OperationKind = "update" if extension_id in self.registry.installed() else "install"
        self._start(extension_id, kind, self._install)

    def uninstall(self, extension_id: str) -> None:
        if extension_id not in self.registry.installed():
            raise _invalid("This extension is not installed")
        self._start(extension_id, "uninstall", self._uninstall)

    async def wait(self, extension_id: str) -> None:
        task = self._tasks.get(extension_id)
        if task is not None:
            _ = await asyncio.wait({task})

    async def close(self) -> None:
        tasks = tuple(self._tasks.values())
        for task in tasks:
            _ = task.cancel()
        _ = await asyncio.gather(*tasks, return_exceptions=True)

    def configure(self, choice: ProjectCheck) -> None:
        installed = self.registry.installed().get(choice.extension_id)
        check = _check(installed, choice.check_id)
        if check is None:
            raise _invalid("This check is not installed")
        fields = {field.name: field for field in check.settings}
        for name, value in choice.settings.items():
            if name not in fields or not self._accepts(fields[name], value):
                raise _invalid(f"Wrong value for the setting {name}")
        for field in check.settings:
            if choice.enabled and field.required \
                    and choice.settings.get(field.name, field.default) == "":
                raise _invalid(f"Fill in the setting: {field.title}")
        self.registry.save_check(choice)
        self.changed()

    def enabled(self, project_id: str) -> tuple[EnabledCheck, ...]:
        """Checks of the project pinned to the active packages."""
        installed = self.registry.installed()
        found: list[EnabledCheck] = []
        for choice in self.registry.checks(project_id):
            extension = installed.get(choice.extension_id)
            check = _check(extension, choice.check_id)
            if choice.enabled and extension is not None and check is not None:
                values = {field.name: choice.settings.get(field.name, field.default)
                          for field in check.settings}
                found.append(EnabledCheck(
                    choice.extension_id, extension.package_sha256,
                    CheckSpec(check.id, check.title, check.kind, check.scope, check.trigger,
                              check.files, check.inputs, check.timeout_s, check.fixes,
                              check.environment),
                    self._encode(values)))
        return tuple(found)

    def _source(self) -> ICatalog:
        if self.catalog is None:
            raise _invalid("The extension catalog is not configured for this delivery")
        return self.catalog

    def _start(self, extension_id: str, kind: OperationKind,
               work: Callable[[str], Awaitable[None]]) -> None:
        if extension_id in self._tasks:
            raise _invalid("Another operation with this extension is still running")
        self.registry.record(extension_id, kind, "running")

        async def operate() -> None:
            error = ""
            try:
                await work(extension_id)
            except asyncio.CancelledError:
                self.registry.record(extension_id, kind, "failed", "AConsole is shutting down")
                raise
            except AconsoleError as failure:
                error = f"{failure.message}. {failure.hint}" if failure.hint else failure.message
            except Exception as failure:
                _LOG.exception("%s of extension %s failed", kind, extension_id)
                error = str(failure) or type(failure).__name__
            self.registry.record(extension_id, kind, "failed" if error else "done", error)

        task = self._tasks[extension_id] = asyncio.create_task(operate())
        task.add_done_callback(lambda _: self._ended(extension_id))
        self.changed()

    def _ended(self, extension_id: str) -> None:
        del self._tasks[extension_id]
        self.changed()

    async def _install(self, extension_id: str) -> None:
        source = self._source()
        _ = await asyncio.to_thread(source.refresh)
        release = self.newest(extension_id)
        if release is None:
            raise _invalid("The catalog has no version for this system")
        archive = await asyncio.to_thread(source.download, release)
        try:
            sha256, manifest = await asyncio.to_thread(self._storage.add, archive)
        finally:
            archive.unlink(missing_ok=True)
        if manifest != release.manifest:
            self._storage.retire(sha256)
            raise _invalid("The package does not match its catalog entry")
        previous = self.registry.installed().get(extension_id)
        self.registry.activate(sha256, manifest)
        if previous is not None and previous.package_sha256 != sha256:
            self._storage.retire(previous.package_sha256)

    async def _uninstall(self, extension_id: str) -> None:
        installed = self.registry.installed()[extension_id]
        self.registry.remove(extension_id)
        self.changed()
        self._storage.retire(installed.package_sha256)


def _check(installed: InstalledExtension | None, check_id: str) -> CheckManifest | None:
    return next((check for check in (installed.manifest.checks if installed else ())
                 if check.id == check_id), None)


def _invalid(message: str) -> AconsoleError:
    return AconsoleError(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, message)
