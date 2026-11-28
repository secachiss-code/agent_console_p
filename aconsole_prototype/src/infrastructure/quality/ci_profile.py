"""Parse an allowlisted ``.aconsole/ci.toml`` into a command profile.

The manifest is ``[ci]`` plus ``[[ci.stages]]`` with name, stack, argv, and
sandbox. ``tomllib.loads`` reads the text. Each stage keeps argv as separate
strings. A shell command, a missing executable, a program outside the passed
policy, and a sandbox that policy does not declare are rejected here, before
a runner receives the profile.
"""

from __future__ import annotations

import tomllib
from collections.abc import Collection, Mapping
from typing import NoReturn, TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.quality.ci_profile_dto import (
    CiCommandPolicy as CiCommandPolicy,
)
from infrastructure.quality.ci_profile_dto import (
    CiProfile as CiProfile,
)
from infrastructure.quality.ci_profile_dto import (
    CiStage as CiStage,
)
from infrastructure.quality.ci_profile_table import parse_table

SHELL_COMMAND_KIND = "shell_command"
MISSING_EXECUTABLE_KIND = "missing_executable"
PROGRAM_DENIED_KIND = "program_denied"
SANDBOX_UNDECLARED_KIND = "sandbox_undeclared"
UNSUPPORTED_VERSION_KIND = "unsupported_version"
MALFORMED_KIND = "malformed"
POLICY_UNREADABLE_KIND = "policy_unreadable"

_VERSION = 1
_HINTS = {
    SHELL_COMMAND_KIND: "Write argv as an array of separate argument strings",
    MISSING_EXECUTABLE_KIND: "Set argv to a non-empty array whose first item is the program",
    PROGRAM_DENIED_KIND: "Choose a program declared by the CI policy",
    SANDBOX_UNDECLARED_KIND: "Choose a sandbox declared by the CI policy",
    UNSUPPORTED_VERSION_KIND: "Use CI profile version 1",
    MALFORMED_KIND: "Fix the .aconsole/ci.toml manifest",
    POLICY_UNREADABLE_KIND: "Pass a CI policy that names programs and sandboxes",
}


class CiProfileParser:
    """Read a manifest and refuse anything the passed policy does not allow."""

    @staticmethod
    def parse(manifest: str, policy: CiCommandPolicy) -> CiProfile:
        """Return the verified profile. Rejection happens before a runner starts."""
        try:
            profile = tomllib.loads(manifest)
        except tomllib.TOMLDecodeError as error:
            _malformed("CI manifest is not valid TOML", error)
        return _verify(profile, policy)


def _verify(loaded: object, policy: CiCommandPolicy) -> CiProfile:
    document = parse_table(loaded, "CI manifest", _malformed)
    ci = parse_table(_field(document, "ci", "CI manifest"), "CI table", _malformed)
    version = _version(_field(ci, "version", "CI profile"))
    fail_fast = _flag(_field(ci, "fail_fast", "CI profile"))
    stages = _stages(_field(ci, "stages", "CI profile"))
    programs = _names(policy.allowed_programs(), "programs")
    sandboxes = _names(policy.allowed_sandboxes(), "sandboxes")
    admitted = tuple(_admit(stage, programs, sandboxes) for stage in stages)
    return CiProfile(version=version, fail_fast=fail_fast, stages=admitted)


def _admit(stage: CiStage, programs: frozenset[str], sandboxes: frozenset[str]) -> CiStage:
    program = stage.argv[0]
    if program not in programs:
        _deny(
            PROGRAM_DENIED_KIND,
            f"Stage '{stage.name}' program '{program}' is outside the CI policy",
        )
    if stage.sandbox not in sandboxes:
        _deny(
            SANDBOX_UNDECLARED_KIND,
            f"Stage '{stage.name}' sandbox '{stage.sandbox}' is not declared by the CI policy",
        )
    return stage


def _stages(value: object) -> tuple[CiStage, ...]:
    if not _list(value):
        _malformed("CI stages are not an array")
    if not value:
        _reject(MISSING_EXECUTABLE_KIND, "CI profile has no executable")
    return tuple(_stage(row, index) for index, row in enumerate(value))


def _stage(value: object, index: int) -> CiStage:
    label = f"CI stage {index + 1}"
    table = parse_table(value, label, _malformed)
    name = _text(table.get("name"), f"{label} name")
    stack = _text(table.get("stack"), f"Stage '{name}' stack")
    if "argv" not in table:
        _reject(MISSING_EXECUTABLE_KIND, f"Stage '{name}' has no executable")
    argv = _argv(table["argv"], name)
    sandbox = _text(table.get("sandbox"), f"Stage '{name}' sandbox")
    return CiStage(name=name, stack=stack, argv=argv, sandbox=sandbox)


def _argv(value: object, stage: str) -> tuple[str, ...]:
    if isinstance(value, str):
        _reject(SHELL_COMMAND_KIND, f"Stage '{stage}' argv is a shell command")
    if not _list(value):
        _malformed(f"Stage '{stage}' argv is not an array of strings")
    if not value:
        _reject(MISSING_EXECUTABLE_KIND, f"Stage '{stage}' argv has no executable")
    argv: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or _controlled(item):
            _malformed(f"Stage '{stage}' argv must contain only strings")
        if item == "":
            if index == 0:
                _reject(MISSING_EXECUTABLE_KIND, f"Stage '{stage}' has no executable")
            _malformed(f"Stage '{stage}' argv contains an empty argument")
        argv.append(item)
    return tuple(argv)


def _version(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value != _VERSION:
        _reject(UNSUPPORTED_VERSION_KIND, "CI profile version is not supported")
    return value


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        _malformed("CI fail_fast is not a boolean")
    return value


def _text(value: object, label: str) -> str:
    if not isinstance(value, str) or value == "" or _controlled(value):
        _malformed(f"{label} is missing")
    return value


def _names(values: object, label: str) -> frozenset[str]:
    if isinstance(values, str | bytes) or not isinstance(values, Collection):
        _deny(POLICY_UNREADABLE_KIND, f"CI {label} allowlist could not be read")
    names: set[str] = set()
    for item in values:
        if not isinstance(item, str) or item == "" or _controlled(item):
            _deny(POLICY_UNREADABLE_KIND, f"CI {label} allowlist could not be read")
        names.add(item)
    return frozenset(names)


def _field(table: Mapping[str, object], key: str, label: str) -> object:
    if key not in table:
        _malformed(f"{label} is missing '{key}'")
    return table[key]


def _controlled(value: str) -> bool:
    return any(ord(char) < 32 for char in value)


def _reject(kind: str, message: str) -> NoReturn:
    _fail(ErrorCode.INVALID_PARAMS, ErrorCategory.VALIDATION, kind, message)


def _deny(kind: str, message: str) -> NoReturn:
    _fail(ErrorCode.POLICY_UNSUPPORTED, ErrorCategory.SECURITY, kind, message)


def _malformed(message: str, cause: BaseException | None = None) -> NoReturn:
    _fail(ErrorCode.PARSE_ERROR, ErrorCategory.VALIDATION, MALFORMED_KIND, message, cause)


def _fail(
    code: ErrorCode,
    category: ErrorCategory,
    kind: str,
    message: str,
    cause: BaseException | None = None,
) -> NoReturn:
    error = AconsoleError(
        code=code,
        category=category,
        message=message,
        hint=_HINTS[kind],
        details={"kind": kind},
    )
    if cause is None:
        raise error
    raise error from cause


def _list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)
