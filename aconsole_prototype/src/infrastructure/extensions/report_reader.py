"""Validate the one JSON report of a run before anything in it counts."""

from __future__ import annotations

import math
from pathlib import Path

import msgspec

from application.interfaces.outbound.extension_runner_protocol import RunJob
from contracts.extension_dto import PROTOCOL_VERSION, RunReport, WireProfile
from domain.analysis.analysis_dto import Finding, FunctionTime, Measurement, Report
from domain.analysis.analysis_enums import CheckKind
from domain.analysis.session_comparison import fingerprint
from infrastructure.extensions.input_snapshot import source_line

MAX_REPORT = 8 * 1024 * 1024
_MAX_MESSAGE = 2000
_MAX_FUNCTIONS = 500
_REPORT = msgspec.json.Decoder(RunReport)


def read_report(raw: bytes, job: RunJob, snapshot: Path) -> Report:
    """Raise ``ValueError`` for a report that is cut off, malformed or out of scope."""
    if len(raw) > MAX_REPORT:
        raise ValueError("the report is longer than 8 MiB")
    try:
        report = _REPORT.decode(raw)
    except msgspec.DecodeError as error:
        raise ValueError(f"the report is not valid: {error}") from error
    if report.protocol != PROTOCOL_VERSION:
        raise ValueError(f"the report uses protocol {report.protocol}")
    if job.check.spec.kind is CheckKind.PROFILE:
        if report.profile is None:
            raise ValueError("the profiler sent no measurement")
        return Report(measurement=_measurement(report.profile))
    if report.findings is None:
        raise ValueError("the report has no findings list")
    known = {record.path for record in job.files}
    cache: dict[str, list[str]] = {}
    findings: list[Finding] = []
    for item in report.findings:
        if item.path not in known:
            raise ValueError(f"the report names a file it was not given: {item.path[:200]!r}")
        if item.line < 1 or item.column < 1 or not item.rule.strip():
            raise ValueError("a finding has no rule or an impossible position")
        findings.append(Finding(
            item.rule[:100], item.severity, item.path, item.line, item.column,
            item.message[:_MAX_MESSAGE],
            fingerprint(item.rule, item.path,
                        source_line(snapshot, item.path, item.line, cache))))
    return Report(findings=tuple(findings))


def read_edits(raw: bytes, job: RunJob) -> tuple[tuple[str, str], ...]:
    """The corrected texts of a ``fix`` run; only files of the job may change."""
    if len(raw) > MAX_REPORT:
        raise ValueError("the report is longer than 8 MiB")
    try:
        report = _REPORT.decode(raw)
    except msgspec.DecodeError as error:
        raise ValueError(f"the report is not valid: {error}") from error
    if report.protocol != PROTOCOL_VERSION or report.files is None:
        raise ValueError("the tool sent no corrected files")
    known = {record.path for record in job.files}
    if any(path not in known for path in report.files):
        raise ValueError("the tool changed a file it was not given")
    return tuple(sorted(report.files.items()))


def _measurement(profile: WireProfile) -> Measurement:
    times = [profile.duration_ms]
    for item in profile.functions:
        times.extend((item.total_ms, item.own_ms))
        if item.calls < 0 or item.line < 0:
            raise ValueError("the measurement has negative counters")
    if any(not math.isfinite(value) or value < 0 for value in times):
        raise ValueError("the measurement has an impossible duration")
    return Measurement(profile.scenario[:500], profile.duration_ms, tuple(
        FunctionTime(item.name[:300], item.path[:500], item.line, item.calls, item.total_ms,
                     item.own_ms) for item in profile.functions[:_MAX_FUNCTIONS]))
