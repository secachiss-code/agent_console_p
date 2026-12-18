"""Summarise one view of the project without ever calling unchecked files clean."""

from __future__ import annotations

from collections.abc import Mapping

from application.interfaces.outbound.project_state_protocol import (
    CheckFacts,
    ProjectSummary,
    StateFacts,
)
from contracts.project_state_dto import (
    CheckStatus,
    FileCoverage,
    Freshness,
    ProjectStatus,
    SessionCounts,
    SeverityCounts,
)
from domain.analysis.analysis_enums import (
    CheckKind,
    CheckTrigger,
    FileState,
    ProjectHealth,
    TargetState,
)
from domain.quality.finding_enums import FindingSeverity


def summarize(summary: ProjectSummary, session_id: str | None) -> ProjectStatus:
    checks = tuple(map(_check, summary.facts.checks))
    files, found, session = summary.files, summary.findings, summary.session
    return ProjectStatus(
        freshness=freshness(summary.facts), checks=checks,
        coverage=FileCoverage(
            files=sum(files.values()), parsed=files.get(FileState.PARSED, 0),
            syntax_errors=files.get(FileState.SYNTAX_ERROR, 0),
            unread=files.get(FileState.UNREADABLE, 0) + files.get(FileState.TOO_LARGE, 0)),
        totals=_severities(found), failed_checks=sum(check.failed > 0 for check in checks),
        session=None if session_id is None else SessionCounts(
            session_id=session_id, started_revision=session.started_revision,
            started_at_ms=session.started_at_ms, appeared=sum(session.appeared.values()),
            errors=session.appeared.get(FindingSeverity.ERROR, 0),
            warnings=session.appeared.get(FindingSeverity.WARNING, 0),
            without_base=session.without_base))


def freshness(facts: StateFacts) -> Freshness:
    checks = tuple(map(_check, facts.checks))
    automatic = [check for check in checks if check.trigger == CheckTrigger.ON_CHANGE
                 and check.kind != CheckKind.PROFILE]
    reasons: list[str] = []
    if facts.index_error is not None:
        reasons.append(f"The file index failed: {facts.index_error}")
    for check in checks:
        name = f"{check.extension_id}/{check.check_id}"
        if check.failed:
            reasons.append(f"{name} failed for {check.failed} scope(s): {check.reason}")
        if check.unread:
            reasons.append(f"{name} could not read {check.unread} file(s)")
    waiting = sum(check.pending for check in automatic)
    updating = facts.updating or waiting > 0 or any(check.running for check in automatic)
    if not automatic:
        health = ProjectHealth.NO_CHECKS
        reasons.append("No checks are enabled for this project")
    elif updating:
        health = ProjectHealth.UPDATING
        reasons.append(f"{waiting} scope(s) wait for a check" if waiting
                       else "The newest changes are still being processed")
    elif reasons:
        health = ProjectHealth.PARTIAL
    else:
        health = ProjectHealth.FINDINGS if facts.has_findings else ProjectHealth.CLEAN
    return Freshness(revision=facts.revision, state_seq=facts.state_seq,
                     observed_at_ms=facts.observed_at_ms, health=health.value,
                     incomplete=tuple(reasons))


def _check(facts: CheckFacts) -> CheckStatus:
    check, targets = facts.check, facts.targets
    return CheckStatus(
        extension_id=check.extension_id, check_id=check.spec.check_id, title=check.spec.title,
        kind=check.spec.kind.value, trigger=check.spec.trigger.value, running=facts.running,
        checked=targets.get(TargetState.FRESH, 0), pending=targets.get(TargetState.PENDING, 0),
        failed=targets.get(TargetState.FAILED, 0), unread=facts.unread, reason=facts.reason,
        fixes=check.spec.fixes)


def _severities(counts: Mapping[FindingSeverity, int]) -> SeverityCounts:
    return SeverityCounts(errors=counts.get(FindingSeverity.ERROR, 0),
                          warnings=counts.get(FindingSeverity.WARNING, 0),
                          notes=counts.get(FindingSeverity.INFO, 0))
