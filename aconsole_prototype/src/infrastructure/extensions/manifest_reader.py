"""Read ``extension.toml`` and reject anything the core could not run safely."""

from __future__ import annotations

import platform
import re
from pathlib import PurePosixPath

import msgspec

from contracts.extension_dto import (
    API_VERSION,
    CheckManifest,
    ExtensionManifest,
    SettingField,
    SettingType,
)
from domain.analysis.analysis_enums import CheckKind, CheckTrigger
from infrastructure.extensions.extension_error import refused

_ID = re.compile(r"[a-z][a-z0-9-]{1,40}")
_VERSION = re.compile(r"(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})\.(0|[1-9]\d{0,5})")
_MAX_TIMEOUT_S = 600
_DECODER = msgspec.toml.decode


def current_platform() -> str:
    return f"linux-{platform.machine()}"


def version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def read_manifest(raw: bytes) -> ExtensionManifest:
    try:
        manifest = _DECODER(raw, type=ExtensionManifest)
    except (msgspec.DecodeError, msgspec.ValidationError, UnicodeDecodeError) as error:
        raise refused(f"The package manifest is invalid: {error}") from error
    check_manifest(manifest)
    return manifest


def check_manifest(manifest: ExtensionManifest) -> None:
    ids = [check.id for check in manifest.checks]
    problem = (
        "unknown extension id" if not _ID.fullmatch(manifest.id)
        else "the version is not X.Y.Z" if not _VERSION.fullmatch(manifest.version)
        else "the entry point is outside the package" if not _inside(manifest.entry)
        else "no checks" if not ids
        else "repeated check ids" if len(ids) != len(set(ids))
        else next((text for check in manifest.checks if (text := _check_problem(check))), ""))
    if problem:
        raise refused(f"The package manifest is invalid: {problem}")


def compatible(manifest: ExtensionManifest) -> bool:
    return manifest.api == API_VERSION and manifest.platform == current_platform()


def _check_problem(check: CheckManifest) -> str:
    if not _ID.fullmatch(check.id):
        return "unknown check id"
    if not check.files or not all(map(_inside, (*check.files, *check.inputs))):
        return f"check {check.id} reads files outside the project"
    if check.kind is CheckKind.PROFILE and check.trigger is not CheckTrigger.MANUAL:
        return "a profiler runs only on request"
    if check.environment not in ("", "python"):
        return f"check {check.id} asks for an unknown environment"
    if not 1 <= check.timeout_s <= _MAX_TIMEOUT_S:
        return f"check {check.id} has a time limit outside 1..{_MAX_TIMEOUT_S} s"
    names = [field.name for field in check.settings]
    if len(names) != len(set(names)) or not all(
            valid_setting(field, field.default) or field.required for field in check.settings):
        return f"check {check.id} has invalid settings"
    return ""


def valid_setting(field: SettingField, value: object) -> bool:
    if field.type is SettingType.BOOLEAN:
        return isinstance(value, bool)
    if field.type is SettingType.INTEGER:
        return isinstance(value, int) and not isinstance(value, bool)
    if not isinstance(value, str) or len(value) > 2000:
        return False
    return value in field.choices if field.type is SettingType.CHOICE else True


def _inside(path: str) -> bool:
    pure = PurePosixPath(path)
    return bool(path) and not pure.is_absolute() and ".." not in pure.parts and "\\" not in path
