"""Validation helpers for the S08 integration preview."""

from __future__ import annotations

import inspect
from pathlib import Path

from application.use_cases.preview_integration_dto import IntegrationPreview
from application.use_cases.preview_integration_protocol import ClockSource
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode


def project(principal: object) -> str:
    raw: object = getattr(principal, "project_id", None)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise invalid("principal.project_id must be a non-empty string", check="project")
    return raw


def required_id(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or "\x00" in value:
        raise invalid(f"{field} must be a non-empty string", check=field)
    return value


def required_ref(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024:
        raise invalid("expected_target_ref must be a non-empty string", check="target_ref")
    if value != value.strip() or value.startswith(("-", "/")) or value.endswith(("/", ".")):
        raise invalid("expected_target_ref is not a safe ref name", check="target_ref")
    if (
        ".." in value
        or "@{" in value
        or "//" in value
        or "\\" in value
        or any(char in value for char in "\x00\t\n\r ~^:?*[\x7f")
    ):
        raise invalid("expected_target_ref is not a safe ref name", check="target_ref")
    for part in value.split("/"):
        if not part or part in {".", ".."} or part.endswith(".lock"):
            raise invalid("expected_target_ref is not a safe ref name", check="target_ref")
    return value


def require_oid(value: object, field: str) -> str:
    if (
        not isinstance(value, str)
        or len(value) not in {40, 64}
        or any(char not in "0123456789abcdef" for char in value)
    ):
        raise AconsoleError(
            code=ErrorCode.GIT_COMMAND_FAILED,
            category=ErrorCategory.INFRA,
            message=f"trusted Git returned an unusable {field}",
            hint="Re-run the preview after checking the worktree and target ref",
            details={"check": field},
        )
    return value


def required_diff(value: object) -> str:
    if not isinstance(value, str):
        raise AconsoleError(
            code=ErrorCode.GIT_COMMAND_FAILED,
            category=ErrorCategory.INFRA,
            message="trusted Git did not return text for the integration diff",
            details={"check": "diff"},
        )
    return value


def worktree(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute():
        raise AconsoleError(
            code=ErrorCode.POLICY_UNSUPPORTED,
            category=ErrorCategory.INFRA,
            message="session worktree must be an absolute path",
            hint="Repair the stored worktree_path and retry the preview",
            details={"check": "worktree"},
        )
    return path


def session_text(session: object, field: str) -> str:
    raw: object = getattr(session, field, None)
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message=f"stored session.{field} is not usable",
            details={"check": field},
        )
    return raw


def authorize_store(store: object, project_id: str) -> None:
    stored: object = getattr(store, "project_id", None)
    if stored is not None and stored != project_id:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"preview store for project {stored} cannot serve {project_id}",
            details={"check": "project", "project_id": project_id},
        )


async def load_session(
    source: object,
    project_id: str,
    session_id: str,
) -> object | None:
    loader: object = getattr(source, "get", None) or getattr(source, "load", None)
    if not callable(loader):
        raise TypeError("preview session source must expose get() or load()")
    raw: object = loader(project_id, session_id)
    if inspect.isawaitable(raw):
        raw = await raw  # pyright: ignore[reportAny]
    return raw


async def save(
    store: object,
    preview: IntegrationPreview,
    diff: str,
) -> None:
    saver: object = getattr(store, "save", None)
    if not callable(saver):
        raise TypeError("preview store must expose save()")
    raw: object = saver(preview, diff)
    if inspect.isawaitable(raw):
        await raw


def expiry(clock: ClockSource, ttl_ms: int) -> int:
    epoch_ms: object = getattr(clock, "epoch_ms", None)
    if callable(epoch_ms):
        raw: object = epoch_ms()
    elif callable(clock):
        raw = clock()
    else:
        raise TypeError("clock must expose epoch_ms() or be callable")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="clock returned an unusable epoch time",
            details={"check": "clock"},
        )
    return raw + ttl_ms


def invalid(message: str, **details: object) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details=details,
    )


__all__ = [
    "authorize_store",
    "expiry",
    "invalid",
    "load_session",
    "project",
    "require_oid",
    "required_diff",
    "required_id",
    "required_ref",
    "save",
    "session_text",
    "worktree",
]
