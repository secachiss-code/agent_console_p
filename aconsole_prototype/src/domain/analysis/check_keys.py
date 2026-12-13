"""Decide which files a check reads and name every report by its exact inputs."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping
from pathlib import PurePosixPath

from domain.analysis.analysis_dto import EnabledCheck, FileRecord, Finding, Target
from domain.analysis.analysis_enums import CheckKind, CheckScope, FileState, TargetState

_UNREAD = frozenset((FileState.UNREADABLE, FileState.TOO_LARGE))


def matches(path: str, patterns: Iterable[str]) -> bool:
    """``patterns`` are globs relative to the project root; ``**`` crosses folders."""
    pure = PurePosixPath(path)
    return any(pure.full_match(pattern) for pattern in patterns)


def digest(*parts: str) -> str:
    """Hash a sequence of texts without ambiguity between neighbours."""
    total = hashlib.sha256()
    for part in parts:
        raw = part.encode("utf-8", "surrogatepass")
        total.update(len(raw).to_bytes(8, "big"))
        total.update(raw)
    return total.hexdigest()


def tool_key(check: EnabledCheck) -> str:
    return digest(check.extension_id, check.spec.check_id, check.package_sha256,
                  check.settings_json)


def readable(files: Mapping[str, FileRecord], patterns: Iterable[str]) -> list[FileRecord]:
    wanted = tuple(patterns)
    return [record for path, record in sorted(files.items())
            if record.state not in _UNREAD and matches(path, wanted)]


def unread(files: Mapping[str, FileRecord], check: EnabledCheck) -> tuple[str, ...]:
    """Files the check should read but the inventory could not."""
    return tuple(sorted(path for path, record in files.items()
                        if record.state in _UNREAD and matches(path, check.spec.files)))


def plan_checks(
    project_id: str, checks: Iterable[EnabledCheck], files: Mapping[str, FileRecord],
) -> dict[tuple[str, str, str], Target]:
    """Every report the project needs now. A measurement is made only on request."""
    return {(*check.key, scope): target
            for check in checks if check.spec.kind is not CheckKind.PROFILE
            for scope, target in wanted_targets(project_id, check, files).items()}


def wanted_targets(
    project_id: str, check: EnabledCheck, files: Mapping[str, FileRecord],
) -> dict[str, Target]:
    """The reports this revision needs, by scope. No matching file needs no report."""
    tool = tool_key(check)
    shared = _set_digest(readable(files, check.spec.inputs))
    matched = readable(files, check.spec.files)
    if check.spec.scope is CheckScope.PROJECT:
        if not matched:
            return {}
        key = digest(project_id, tool, shared, _set_digest(matched))
        return {"": Target(*check.key, "", key, tool)}
    return {record.path: Target(
        *check.key, record.path,
        digest(project_id, tool, shared, record.path, record.digest), tool)
        for record in matched}


def by_scope(scope: CheckScope, findings: Iterable[Finding]) -> dict[str, list[Finding]]:
    """Divide one report between the targets it answers."""
    found: dict[str, list[Finding]] = {}
    for finding in findings:
        found.setdefault("" if scope is CheckScope.PROJECT else finding.path, []).append(finding)
    return found


def _set_digest(records: Iterable[FileRecord]) -> str:
    return digest(*(text for record in records for text in (record.path, record.digest)))


def waiting(
    targets: Iterable[Target], key: tuple[str, str], *, rerun: bool = False,
) -> list[Target]:
    """The targets of a check that still need a result, or all of them for a repeat."""
    return [item for item in targets if (item.extension_id, item.check_id) == key
            and (rerun or item.state is TargetState.PENDING)]
