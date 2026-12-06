"""Validation, gates, timeout reports, and cleanup for the E3 lifecycle."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable

from application.interfaces.outbound.ci_profile_runner_protocol import (
    ICiProfileRunner,
    VerifiedCiProfile,
)
from application.use_cases.run_ci_profile import RunCiProfile
from bootstrap.diagnostic_lifecycle_dto import DiagnosticRequest
from bootstrap.diagnostic_lifecycle_protocol import AnalysisServices, ProjectGate
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.ingest_dto import SafeError
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.quality.ci_profile_report_dto import (
    CiProfileReport,
    CiRunStatus,
    CiStageResult,
)

DIAGNOSTIC_FEATURE = "diagnostics"


def confirmed_request(value: object) -> DiagnosticRequest:
    """Reject a request that cannot name a project, profile, and target."""
    if not isinstance(value, DiagnosticRequest):
        raise _invalid("request must be a DiagnosticRequest", check="request")
    _ = confirmed_project_id(value.project_id)
    target = getattr(value.target, "worktree", None)
    if not isinstance(target, str) or not target or "\x00" in target:
        raise _invalid("diagnostic target must name a worktree", check="target")
    if getattr(value.profile, "stages", None) is None:
        raise _invalid("diagnostic profile must expose stages", check="profile")
    return value


def confirmed_project_id(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise _invalid("project_id must be a non-empty string", check="project")
    return value


def confirmed_deadline(value: object) -> float:
    """Return one finite absolute monotonic deadline."""
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
        or not math.isfinite(float(value))
        or float(value) <= 0.0
    ):
        raise _invalid("deadline must be a finite positive loop time", check="deadline")
    return float(value)


def confirm_project(projects: ProjectGate | None, project_id: str) -> None:
    """Require the owner's published E1 before any E3 resource appears."""
    if projects is None:
        return
    if projects.is_active(project_id):
        return
    raise AconsoleError(
        code=ErrorCode.SERVER_BUSY,
        category=ErrorCategory.INFRA,
        message=f"project {project_id} is not active",
        retryable=True,
        hint="Open the project before requesting a diagnostic profile",
        details={"check": "project", "project_id": project_id},
    )


def timed_out_report(profile: VerifiedCiProfile) -> CiProfileReport:
    """Describe a deadline that stopped the command before a report arrived."""
    stages = tuple(
        CiStageResult(
            name=stage.name,
            status=CiRunStatus.TIMED_OUT,
            exit_code=None,
            output="",
            findings=(),
        )
        for stage in profile.stages
    )
    return CiProfileReport(status=CiRunStatus.TIMED_OUT, stages=stages)


def select_runner(
    services: AnalysisServices | None,
    *,
    runner: ICiProfileRunner | None,
    factory: Callable[[], ICiProfileRunner] | None,
) -> ICiProfileRunner:
    """Create the command's I18 runner only when a command is requested."""
    if runner is not None:
        return runner
    if factory is not None:
        return factory()
    if services is not None:
        return services.analysis()
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="E3 analysis services are not configured",
        hint="Pass ExecutionServices or a runner to DiagnosticLifecycle",
        details={"check": "analysis_services"},
    )


async def execute_profile(
    runner: ICiProfileRunner,
    request: DiagnosticRequest,
    deadline: float,
) -> CiProfileReport:
    """Run one verified profile through I18 with the shared deadline."""
    scenario = RunCiProfile(runner)
    invoke = scenario.execute
    return await invoke(
        request.profile,
        target=request.target,
        deadline=deadline,
    )


async def settle(task: asyncio.Task[CiProfileReport]) -> None:
    """Cancel a worker if needed and always consume its terminal result."""
    if not task.done():
        _ = task.cancel()
    _ = await asyncio.gather(task, return_exceptions=True)


def publish_failure(registry: FeatureRegistry, error: BaseException) -> None:
    """Store only the exception type in the diagnostic-safe registry."""
    _ = registry.mark_unavailable(
        DIAGNOSTIC_FEATURE,
        SafeError(
            "diagnostics_run_failed",
            "E3 diagnostic command failed",
            {"type": type(error).__name__},
        ),
    )


def publish_stopped(registry: FeatureRegistry) -> None:
    _ = registry.mark_stopped(DIAGNOSTIC_FEATURE)


def _invalid(message: str, *, check: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


__all__ = [
    "DIAGNOSTIC_FEATURE",
    "confirm_project",
    "confirmed_deadline",
    "confirmed_project_id",
    "confirmed_request",
    "execute_profile",
    "publish_failure",
    "publish_stopped",
    "select_runner",
    "settle",
    "timed_out_report",
]
