"""Browser commands about project checks and extensions."""

from __future__ import annotations

import msgspec


class AnalysisStatusParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str | None = None


class AnalysisFindingsParams(
    msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True,
):
    session_id: str | None = None
    path: str = ""
    rule: str = ""
    severity: str = ""
    extension: str = ""
    since_start: bool = False
    check_id: str = ""
    search: str = ""
    role: str = ""
    limit: int = 20
    cursor: str = ""


class AnalysisGroupsParams(
    msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True,
):
    session_id: str | None = None
    group_by: str = "rule"
    parent: str = ""
    path: str = ""
    rule: str = ""
    severity: str = ""
    extension: str = ""
    check_id: str = ""
    search: str = ""
    since_start: bool = False
    role: str = ""
    limit: int = 50
    cursor: str = ""


class AnalysisSnippetParams(
    msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True,
):
    path: str
    line: int
    digest: str = ""
    session_id: str | None = None


class AnalysisRunsParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    session_id: str | None = None
    run_id: str = ""
    failed: bool = False
    limit: int = 20
    cursor: str = ""


class AnalysisFileParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    path: str
    session_id: str | None = None


class AnalysisRunParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """Run a manual check, or retry one that failed."""

    extension_id: str
    check_id: str


class AnalysisBaselineParams(
    msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True,
):
    session_id: str


class ExtensionParams(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    extension_id: str


class ExtensionConfigureParams(
    msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True,
):
    extension_id: str
    check_id: str
    enabled: bool
    settings: dict[str, str | int | bool] = {}


class SettingView(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    title: str
    type: str
    """``string``, ``integer``, ``boolean`` or ``choice``."""
    choices: tuple[str, ...]
    required: bool
    value: str | int | bool


class CheckView(msgspec.Struct, frozen=True, kw_only=True):
    check_id: str
    title: str
    kind: str
    scope: str
    trigger: str
    files: tuple[str, ...]
    inputs: tuple[str, ...]
    enabled: bool
    """In the open project."""
    settings: tuple[SettingView, ...]


class ExtensionView(msgspec.Struct, frozen=True, kw_only=True):
    """One card: the installed version, the newest fitting one, or both."""

    extension_id: str
    title: str
    publisher: str
    description: str
    languages: tuple[str, ...]
    installed_version: str | None
    available_version: str | None
    """The newest version for this system; ``None`` when the catalog has none."""
    update_available: bool
    platforms: tuple[str, ...]
    """Systems the catalog publishes this extension for."""
    checks: tuple[CheckView, ...]
    projects: tuple[str, ...]
    """Names of the projects where at least one check is on."""
    operation: str
    """``install``, ``update`` or ``uninstall`` while it runs, else empty."""
    error: str
    """Why the last operation failed."""


class ExtensionList(msgspec.Struct, frozen=True, kw_only=True):
    extensions: tuple[ExtensionView, ...]
    catalog_configured: bool
    catalog_received_at_ms: int | None
    platform: str
    obstacle: str
    """Why installed extensions cannot run on this machine, or empty."""
    catalog_bundled: bool = False
