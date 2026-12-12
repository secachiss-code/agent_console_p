"""Ports of extension management: the catalog, the files and the registry."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from contracts.extension_dto import CatalogIndex, CatalogRelease, ExtensionManifest

type OperationKind = Literal["install", "update", "uninstall"]
type OperationState = Literal["running", "done", "failed"]


@dataclass(frozen=True, slots=True)
class InstalledExtension:
    package_sha256: str
    manifest: ExtensionManifest
    installed_at_ms: int


@dataclass(frozen=True, slots=True)
class ExtensionOperation:
    extension_id: str
    kind: OperationKind
    state: OperationState
    error: str
    updated_at_ms: int


@dataclass(frozen=True, slots=True)
class ProjectCheck:
    """A person's choice for one check in one project."""

    project_id: str
    extension_id: str
    check_id: str
    enabled: bool
    settings: dict[str, str | int | bool]


class ICatalog(Protocol):
    """Read the verified package catalog and fetch a package for the installer."""

    def cached(self) -> tuple[CatalogIndex, int] | None: ...

    def refresh(self) -> CatalogIndex: ...

    def download(self, release: CatalogRelease) -> Path: ...


class IPackageStorage(Protocol):
    def add(self, archive: Path) -> tuple[str, ExtensionManifest]: ...

    def retire(self, sha256: str) -> None: ...

    def sweep(self, active: Iterable[str]) -> None: ...


class IExtensionRegistry(Protocol):
    """Settings contour; every call runs on the thread that owns the settings."""

    def installed(self) -> dict[str, InstalledExtension]: ...

    def activate(self, sha256: str, manifest: ExtensionManifest) -> None: ...

    def remove(self, extension_id: str) -> None: ...

    def operations(self) -> dict[str, ExtensionOperation]: ...

    def record(self, extension_id: str, kind: OperationKind, state: OperationState,
               error: str = "") -> None: ...

    def interrupt(self) -> None: ...

    def checks(self, project_id: str | None = None) -> tuple[ProjectCheck, ...]: ...

    def save_check(self, check: ProjectCheck) -> None: ...
