"""Browser-owned PTY sessions for explicitly selected registered CLI profiles."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_terminal_approvals import abandon, follow_exit, prepare_launch
from bootstrap.browser_terminal_entry import BrowserTerminal
from bootstrap.browser_terminal_status import BrowserTerminalLimits
from bootstrap.settings_lease import SettingsLease
from contracts import command_dto as dto
from contracts.cli_limits_dto import RunningCliLimits
from contracts.pty_frame import MAX_PAYLOAD_BYTES, PtyFrame, PtyFrameKind
from core.errors.aconsole_error import AconsoleError
from infrastructure.agents.claude_quota_capture import prepare_claude_capture
from infrastructure.persistence.terminal_profile_store import (
    profile_executable,
    save_profile,
    session_profile,
)
from infrastructure.pty.local_pty_launch import LocalPtyLaunch, local_path
from infrastructure.pty.pty_error import PtyError
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_services import ExecutionServices
from presentation.transport.pty_command_scope import geometry, pty_id
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway
from presentation.transport.ws_gateway_dto import PtySubscription

type _Resolve = Callable[[Principal, str], Awaitable[Path]]
type _Sink = Callable[[bytes], None]


@final
class BrowserTerminals:
    def __init__(
        self, resolve: _Resolve, settings: SettingsLease, execution: ExecutionServices | None,
        *, local: bool, approvals: BrowserApprovals | None = None,
    ) -> None:
        self._approvals = approvals
        self._resolve = resolve
        self._settings = settings
        self._execution = execution
        self._local = local
        self._manager = PtyManager()
        self._sessions: dict[str, BrowserTerminal] = {}
        self._limits = BrowserTerminalLimits(settings)
        self._gateway: WsGateway | None = None
        self._launch_lock = asyncio.Lock()
        self._closed = False

    def register(self, router: RpcRouter) -> None:
        router.register("pty.create", dto.PtyCreateParams, self.start)
        router.register("pty.status", dto.PtyStatusParams, self.status)
        router.register("pty.subscribe", dto.PtySubscribeParams, self.subscribe)
        router.register("pty.resize", dto.PtyResizeParams, self.resize)
        router.register("pty.stop", dto.PtyStopParams, self.stop)
        router.register("pty.runningLimits", None, self.running_limits)

    def attach(self, gateway: WsGateway) -> None:
        self._gateway = gateway

    async def start(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.PtyCreateParams):
            raise _invalid("Invalid terminal request.")
        cols, rows = geometry(raw.cols, raw.rows)
        async with self._launch_lock:
            if self._closed or (not self._local and self._execution is None):
                raise _invalid("Agent execution is disabled for this daemon.")
            root = await self._resolve(principal, raw.session_id)
            existing = self._sessions.get(raw.session_id)
            if existing is not None and existing.session.master_fd is not None:
                if raw.profile_id not in (None, existing.profile):
                    raise _invalid("Stop the running agent before changing the profile.")
                return existing.status()
            settings = self._settings.connection
            profile = raw.profile_id or session_profile(settings, principal.project_id,
                                                        raw.session_id)
            executable = profile_executable(settings, profile) if profile else None
            if executable is not None and self._execution is None:
                executable = local_path(executable)
            if executable is None or not (executable.is_absolute() and executable.is_file()
                                          and os.access(executable, os.X_OK)):
                raise _invalid("Choose a registered agent with an available executable.")
            assert profile is not None
            with settings:
                save_profile(settings, principal.project_id, raw.session_id, profile)
            terminal_id: UUID | None = None
            launch = LocalPtyLaunch(root, executable) if self._execution is None else None
            capture = prepare_claude_capture(launch)
            launch, agent = await prepare_launch(
                self._approvals, launch, capture, principal.project_id, raw.session_id, profile)

            def emit(chunk: bytes) -> None:
                if terminal_id is not None:
                    current = self._sessions.get(raw.session_id)
                    if current is not None and current.pty_id == terminal_id:
                        current.mark_output()
                    self._output(principal.project_id, terminal_id, chunk)

            def build(_sink: _Sink) -> PtySession:
                if self._execution is not None:
                    return self._execution.agent(
                        root, (str(executable),), emit,
                        deadline=asyncio.get_running_loop().time() + 20.0,
                    )
                if launch is None:
                    raise RuntimeError("Local CLI execution is unavailable")
                return PtySession(launch, emit)

            try:
                handle = await self._manager.start(raw.session_id, build)
                terminal_id = handle.pty_id
                session = self._manager.get_session(raw.session_id, handle.pty_id)
                session.resize(cols, rows)
            except (OSError, RuntimeError, LookupError, ValueError, AconsoleError) as error:
                if capture is not None:
                    capture.close()
                abandon(self._approvals, agent)
                _ = await self._manager.stop(raw.session_id)
                raise _invalid(f"Could not start {profile}: {error}") from error

            terminal = BrowserTerminal(principal.project_id, profile, handle.pty_id, session,
                                       launch, capture)
            self._sessions[raw.session_id] = terminal
            if capture is not None:
                _ = asyncio.create_task(terminal.close_capture_on_exit())
            follow_exit(self._approvals, agent, launch, session)
            return terminal.status()

    async def status(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.PtyStatusParams):
            raise _invalid("Invalid terminal status request.")
        _ = await self._resolve(principal, raw.session_id)
        entry = self._sessions.get(raw.session_id)
        if entry is not None:
            return entry.status()
        profile = session_profile(self._settings.connection, principal.project_id, raw.session_id)
        return {"running": False, "profile_id": profile, "pty_id": None, "exit_code": None}

    def subscribe(self, principal: Principal, raw: object) -> PtySubscription:
        if not isinstance(raw, dto.PtySubscribeParams):
            raise _invalid("Invalid terminal subscription.")
        entry = self._get(principal, raw.session_id, pty_id(raw.pty_id))
        return PtySubscription(entry.pty_id, entry.session.ring.snapshot())

    def resize(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.PtyResizeParams):
            raise _invalid("Invalid terminal size.")
        entry = self._get(principal, raw.session_id, pty_id(raw.pty_id))
        if entry.session.master_fd is not None:
            entry.mark_input()
            entry.session.resize(*geometry(raw.cols, raw.rows))
        return entry.status()

    async def stop(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.PtyStopParams):
            raise _invalid("Invalid stop request.")
        async with self._launch_lock:
            entry = self._get(principal, raw.session_id, pty_id(raw.pty_id))
            _ = await self._manager.stop(raw.session_id)
            return entry.status()

    async def stop_sessions(
        self, project_id: str, session_id: str | None = None, *, forget: bool = True,
    ) -> None:
        """Stop the CLI of one session, or of every session of a project."""
        async with self._launch_lock:
            keys = [key for key, entry in self._sessions.items()
                    if entry.project_id == project_id and session_id in (None, key)]
            _ = await asyncio.gather(*(self._manager.stop(key) for key in keys))
            for key in keys if forget else ():
                _ = self._sessions.pop(key, None)

    def running_limits(self, principal: Principal, _raw: object) -> tuple[RunningCliLimits, ...]:
        return self._limits.list(principal.project_id, self._sessions.items())

    def write(self, principal: Principal, terminal: UUID, payload: bytes) -> None:
        for entry in self._sessions.values():
            if entry.pty_id == terminal and entry.project_id == principal.project_id:
                try:
                    entry.mark_input()
                    entry.session.write_input(payload)
                except PtyError as error:
                    raise _invalid(str(error)) from error
                return

    async def close_before(self, _deadline: float) -> None:
        self._closed = True
        async with self._launch_lock:
            _ = await asyncio.gather(*(self._manager.stop(key) for key in self._sessions))
            await self._limits.close()

    def _get(self, principal: Principal, session_id: str, terminal: UUID) -> BrowserTerminal:
        entry = self._sessions.get(session_id)
        if entry is None or entry.pty_id != terminal or entry.project_id != principal.project_id:
            raise _invalid("This terminal is unavailable in the selected session.")
        return entry

    def _output(self, project: str, terminal: UUID, chunk: bytes) -> None:
        if self._gateway is not None:
            for offset in range(0, len(chunk), MAX_PAYLOAD_BYTES):
                _ = self._gateway.publish_pty(PtyFrame(
                    PtyFrameKind.OUTPUT, terminal, chunk[offset:offset + MAX_PAYLOAD_BYTES],
                ), project_id=project)
