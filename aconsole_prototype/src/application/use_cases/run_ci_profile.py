"""Run a verified CI profile in AnalysisTarget.

The synchronous check port cannot carry the target, the deadline, or
diagnostics. This scenario calls ``ICiProfileRunner`` and publishes
stages in profile order. A later timeout does not drop an earlier stage.
"""

from __future__ import annotations

from typing import final

from application.interfaces.outbound.analysis_target import AnalysisTarget
from application.interfaces.outbound.ci_profile_runner_protocol import (
    ICiProfileRunner,
    VerifiedCiProfile,
)
from domain.quality.ci_profile_report_dto import (
    CiProfileReport,
    CiStageResult,
    profile_status,
)


@final
class RunCiProfile:
    """Hand a verified profile to the analysis runner and keep stage order."""

    def __init__(self, checks: ICiProfileRunner) -> None:
        self._checks = checks

    async def execute(
        self,
        profile: VerifiedCiProfile,
        *,
        target: AnalysisTarget,
        deadline: float,
    ) -> CiProfileReport:
        """Pass ``target`` and ``deadline`` through and restore profile order."""
        checks = self._checks
        analysis_target = target
        report = await checks.run_profile(
            profile,
            target=analysis_target,
            deadline=deadline,
        )
        return _in_profile_order(profile, report)


def _in_profile_order(profile: VerifiedCiProfile, report: CiProfileReport) -> CiProfileReport:
    remaining = list(report.stages)
    ordered: list[CiStageResult] = []
    for stage in profile.stages:
        matched = _pull(remaining, stage.name)
        if matched is not None:
            ordered.append(matched)
    return CiProfileReport(status=profile_status(ordered), stages=tuple(ordered))


def _pull(remaining: list[CiStageResult], name: str) -> CiStageResult | None:
    for index, stage in enumerate(remaining):
        if stage.name == name:
            return remaining.pop(index)
    return None
