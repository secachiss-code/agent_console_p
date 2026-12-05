"""Admit one configured agent profile and hand its launch to PtyManager.

Every refusal happens before the PTY factory is built: the profile must be
available, advertise its required capabilities, request a supported mode, and
name a guest executable declared by the runtime profile. The runtime backend
must be executable, and T15's guard must allow the profile when it requires
Ingest hooks. Only then does P06 allocate the PTY and call P03's isolator.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, final

from bootstrap.ingest_lifecycle import ensure_profile_can_launch
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from infrastructure.agents.agent_profile_dto import AgentProfile
from infrastructure.pty.pty_manager import PtyHandle, PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.runtime_profile import RuntimeProfile

type OutputSink = Callable[[bytes], None]


class _AgentServices(Protocol):
    def agent(
        self,
        worktree: Path,
        argv: tuple[str, ...],
        on_output: OutputSink,
        *,
        deadline: float,
        env: tuple[tuple[str, str], ...] = (),
    ) -> PtySession: ...


@final
class AgentLauncher:
    """Compose a checked profile into one session-owned PTY."""

    def __init__(
        self,
        pty_manager: PtyManager,
        services: _AgentServices,
        runtime: RuntimeProfile,
        *,
        guard: Callable[[AgentProfile], None] = ensure_profile_can_launch,
    ) -> None:
        self._pty_manager: PtyManager = pty_manager
        self._services: _AgentServices = services
        self._runtime: RuntimeProfile = runtime
        self._guard: Callable[[AgentProfile], None] = guard

    async def launch(
        self,
        profile: AgentProfile,
        session: WorkSession,
        *,
        deadline: float,
    ) -> PtyHandle:
        """Start ``profile`` in ``session`` or refuse before PTY allocation."""
        worktree = self._admit(profile, session, deadline)
        argv = profile.argv

        def build(emit: OutputSink) -> PtySession:
            return self._services.agent(
                worktree,
                argv,
                on_output=emit,
                deadline=deadline,
                env=(),
            )

        return await self._pty_manager.start(session.session_id, build)

    def _admit(
        self,
        profile: AgentProfile,
        session: WorkSession,
        deadline: float,
    ) -> Path:
        if not profile.available:
            raise _refuse(
                "availability",
                f"Agent profile '{profile.name}' is unavailable",
                profile=profile,
            )
        missing = profile.required_capabilities - profile.capabilities
        if missing:
            raise _refuse(
                "capabilities",
                f"Agent profile '{profile.name}' lacks required capabilities",
                profile=profile,
                missing=sorted(missing),
            )
        if not profile.mode_supported:
            raise _refuse(
                "mode",
                f"Agent profile '{profile.name}' does not support mode '{profile.mode}'",
                profile=profile,
                mode=profile.mode,
                supported=sorted(profile.supported_modes),
            )
        _require_backend(self._runtime, profile)
        _require_executable(self._runtime, profile)
        self._guard(profile)
        worktree = _worktree(session)
        if deadline <= asyncio.get_running_loop().time():
            raise TimeoutError("agent launch deadline has expired")
        return worktree


def _require_backend(runtime: RuntimeProfile, profile: AgentProfile) -> None:
    backend = runtime.backend_binary
    try:
        usable = backend.is_absolute() and backend.is_file() and os.access(backend, os.X_OK)
    except OSError:
        usable = False
    if not usable:
        raise _refuse(
            "backend",
            "Agent runtime backend is unavailable",
            profile=profile,
            backend=str(backend),
        )


def _require_executable(runtime: RuntimeProfile, profile: AgentProfile) -> None:
    executable = profile.executable
    if not executable.startswith("/") or "\x00" in executable:
        raise _refuse(
            "executable",
            "Agent executable must be an absolute guest path",
            profile=profile,
            executable=executable,
        )
    if executable not in runtime.programs:
        raise _refuse(
            "executable",
            f"Agent executable '{executable}' is not declared by the runtime profile",
            profile=profile,
            executable=executable,
        )


def _worktree(session: WorkSession) -> Path:
    session_id = _text(session.session_id)
    if session_id is None:
        raise _invalid("session", "agent launch needs a confirmed session")
    raw = _text(session.worktree_path)
    if raw is None:
        raise _invalid("worktree", f"Session '{session_id}' has no worktree")
    try:
        worktree = Path(raw).resolve(strict=True)
    except OSError as error:
        raise _invalid("worktree", f"Session '{session_id}' worktree is unavailable") from error
    if not worktree.is_dir():
        raise _invalid("worktree", f"Session '{session_id}' worktree is not a directory")
    return worktree


def _refuse(
    check: str,
    message: str,
    *,
    profile: AgentProfile,
    **details: object,
) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.SECURITY,
        message=message,
        hint="Choose a configured profile and an executable declared by the runtime",
        details={"check": check, "profile": profile.profile_id, **details},
    )


def _invalid(check: str, message: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        details={"check": check},
    )


def _text(value: object) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


__all__ = ["AgentLauncher", "AgentProfile", "OutputSink", "PtyHandle"]
