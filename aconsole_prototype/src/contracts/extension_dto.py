"""Wire formats of extensions: package manifest, catalog, and the run protocol."""

from __future__ import annotations

from enum import StrEnum

import msgspec

from domain.analysis.analysis_enums import CheckKind, CheckScope, CheckTrigger
from domain.quality.finding_enums import FindingSeverity

API_VERSION = 1
PROTOCOL_VERSION = 1

type SettingValue = str | int | bool


class SettingType(StrEnum):
    STRING = "string"
    INTEGER = "integer"
    BOOLEAN = "boolean"
    CHOICE = "choice"


class SettingField(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """One value a person may change for a project."""

    name: str
    title: str
    type: SettingType
    default: str | int | bool
    choices: tuple[str, ...] = ()
    required: bool = False


class CheckManifest(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: str
    title: str
    kind: CheckKind
    scope: CheckScope
    trigger: CheckTrigger
    files: tuple[str, ...]
    inputs: tuple[str, ...] = ()
    timeout_s: int = 60
    settings: tuple[SettingField, ...] = ()
    fixes: bool = False
    """The entry point also answers ``mode: fix`` with corrected file texts."""
    environment: str = ""
    """``python``: the project's virtual environment is readable at ``/env``."""


class ExtensionManifest(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``extension.toml`` at the root of a package."""

    id: str
    title: str
    publisher: str
    version: str
    api: int
    platform: str
    entry: str
    checks: tuple[CheckManifest, ...]
    description: str = ""
    languages: tuple[str, ...] = ()


class CatalogRelease(msgspec.Struct, frozen=True, kw_only=True):
    """One published package; ``target`` is its name in the signed metadata."""

    target: str
    manifest: ExtensionManifest


class CatalogIndex(msgspec.Struct, frozen=True, kw_only=True):
    """The signed ``catalog.json``."""

    format: int
    releases: tuple[CatalogRelease, ...]


class RunRequest(msgspec.Struct, frozen=True, kw_only=True):
    """What the entry point reads from stdin."""

    protocol: int
    check: str
    revision: int
    root: str
    paths: tuple[str, ...]
    inputs: tuple[str, ...]
    settings: dict[str, str | int | bool]
    mode: str = "check"
    """``check`` reports findings; ``fix`` corrects ``rules`` in ``paths``."""
    focus: tuple[str, ...] = ()
    """Files whose findings are wanted; the rest of ``paths`` is only context."""
    rules: tuple[str, ...] = ()


class WireFinding(msgspec.Struct, frozen=True, kw_only=True):
    rule: str
    severity: FindingSeverity
    path: str
    line: int
    message: str
    column: int = 1


class WireFunction(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    path: str
    line: int
    calls: int
    total_ms: float
    own_ms: float


class WireProfile(msgspec.Struct, frozen=True, kw_only=True):
    scenario: str
    duration_ms: float
    functions: tuple[WireFunction, ...]


class RunReport(msgspec.Struct, frozen=True, kw_only=True):
    """What the entry point prints to stdout. A profiler sends ``profile`` instead."""

    protocol: int
    findings: tuple[WireFinding, ...] | None = None
    profile: WireProfile | None = None
    files: dict[str, str] | None = None
    """``mode: fix``: the new text of every file the tool changed."""
