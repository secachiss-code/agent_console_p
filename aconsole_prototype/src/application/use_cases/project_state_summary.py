"""Summarise one view of the project without ever calling unchecked files clean."""

from __future__ import annotations

from collections import Counter

from application.interfaces.outbound.project_state_protocol import ProjectState
from contracts.project_state_dto import (
    CheckStatus,
    FileCoverage,
    Freshness,
    ProjectStatus,
    SessionCounts,
    SeverityCounts,
)
from domain.analysis.analysis_dto import EnabledCheck
from domain.analysis.analysis_enums import (
    CheckKind,
    CheckTrigger,
    FileState,
    ProjectHealth,
    SessionMark,
    TargetState,
)
from domain.analysis.check_keys import unread
from domain.analysis.session_comparison import mark_findings
from domain.quality.finding_enums import FindingSeverity

APPEARED = (SessionMark.NEW, SessionMark.WORSE)


def summarize(state: ProjectState, session_id: str | None) -> ProjectStatus:
    checks = tuple(_check(state, check) for check in state.checks)
    return ProjectStatus(
        freshness=freshness(state, checks), coverage=_coverage(state), checks=checks,
        totals=_severities(Counter(item.finding.severity for item in state.findings)),
        failed_checks=sum(check.failed > 0 for check in checks),
        session=None if session_id is None else _session(state, session_id))


def freshness(
    state: ProjectState, checks: tuple[CheckStatus, ...] | None = None,
) -> Freshness:
    checks = checks if checks is not None else tuple(
        _check(state, check) for check in state.checks)
    automatic = [check for check in checks if check.trigger == CheckTrigger.ON_CHANGE
                 and check.kind != CheckKind.PROFILE]
    reasons: list[str] = []
    if state.index_error is not None:
        reasons.append(f"The file index failed: {state.index_error}")
    for check in checks:
        name = f"{check.extension_id}/{check.check_id}"
        if check.failed:
            reasons.append(f"{name} failed for {check.failed} scope(s): {check.reason}")
        if check.unread:
            reasons.append(f"{name} could not read {check.unread} file(s)")
    waiting = sum(check.pending for check in automatic)
    updating = state.updating or waiting > 0 or any(check.running for check in automatic)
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
        health = ProjectHealth.FINDINGS if state.findings else ProjectHealth.CLEAN
    return Freshness(revision=state.revision, state_seq=state.state_seq,
                     observed_at_ms=state.observed_at_ms, health=health.value,
                     incomplete=tuple(reasons))


def _check(state: ProjectState, check: EnabledCheck) -> CheckStatus:
    targets = [item for item in state.targets
               if (item.extension_id, item.check_id) == check.key]
    states = Counter(item.state for item in targets)
    runs = {run.run_id: run for run in state.runs}
    failed = next((runs[item.run_id] for item in targets
                   if item.state is TargetState.FAILED and item.run_id in runs), None)
    return CheckStatus(
        extension_id=check.extension_id, check_id=check.spec.check_id, title=check.spec.title,
        kind=check.spec.kind.value, trigger=check.spec.trigger.value,
        running=check.key in state.running, checked=states[TargetState.FRESH],
        pending=states[TargetState.PENDING], failed=states[TargetState.FAILED],
        unread=len(unread(state.files, check)), reason="" if failed is None else failed.reason)


def _coverage(state: ProjectState) -> FileCoverage:
    states = Counter(record.state for record in state.files.values())
    return FileCoverage(
        files=len(state.files), parsed=states[FileState.PARSED],
        syntax_errors=states[FileState.SYNTAX_ERROR],
        unread=states[FileState.UNREADABLE] + states[FileState.TOO_LARGE])


def _session(state: ProjectState, session_id: str) -> SessionCounts:
    baseline = state.baseline
    marked = mark_findings(state.findings, baseline) if baseline is not None else []
    appeared = [item for item, mark in marked if mark in APPEARED]
    counts = Counter(item.finding.severity for item in appeared)
    return SessionCounts(
        session_id=session_id, started_revision=None if baseline is None else baseline.revision,
        started_at_ms=None if baseline is None else baseline.created_at_ms,
        appeared=len(appeared), errors=counts[FindingSeverity.ERROR],
        warnings=counts[FindingSeverity.WARNING],
        without_base=sum(mark is SessionMark.NO_BASE for _, mark in marked))


def _severities(counts: Counter[FindingSeverity]) -> SeverityCounts:
    return SeverityCounts(errors=counts[FindingSeverity.ERROR],
                          warnings=counts[FindingSeverity.WARNING],
                          notes=counts[FindingSeverity.INFO])
