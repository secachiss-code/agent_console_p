"""Browser-owned PTY sessions for explicitly selected registered CLI profiles."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from collections.abc import Awaitable, Callable
from typing import final
from uuid import UUID

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.browser_errors import invalid as _invalid
from bootstrap.browser_terminal_approvals import servers_stopped
from bootstrap.browser_terminal_entry import BrowserTerminal, TerminalKey, stopped_status
from bootstrap.browser_terminal_launch import TerminalLauncher, manager_key
from bootstrap.browser_terminal_profile import SessionHome
from bootstrap.browser_terminal_status import BrowserTerminalLimits
from bootstrap.fix_agent_hold import held, refusal
from bootstrap.settings_lease import SettingsLease
from bootstrap.terminal_exits import TerminalExits
from contracts import command_dto as dto
from contracts.cli_limits_dto import RunningCliLimits
from contracts.pty_frame import MAX_PAYLOAD_BYTES, PtyFrame, PtyFrameKind
from infrastructure.agents.dialog_state import dialog_path, read_dialog_cached
from infrastructure.pty.pty_error import PtyError
from infrastructure.pty.pty_manager import PtyManager
from infrastructure.runtime.execution_services import ExecutionServices
from presentation.transport.pty_command_scope import geometry, pty_id
from presentation.transport.rpc_router import RpcRouter
from presentation.transport.ws_gateway import WsGateway
from presentation.transport.ws_gateway_dto import PtySubscription

type _Resolve = Callable[[Principal, str], Awaitable[SessionHome]]
_CLOSE_RESERVE_S = 2.0  # for closing the databases after the last usage reads


@final
class BrowserTerminals:
    def __init__(
        self, resolve: _Resolve, settings: SettingsLease, execution: ExecutionServices | None,
        *, local: bool, approvals: BrowserApprovals | None = None,
    ) -> None:
        self._resolve = resolve
        self._settings = settings
        self._execution = execution
        self._local = local
        self._manager = PtyManager()
        self._sessions: dict[TerminalKey, BrowserTerminal] = {}
        self._exits = TerminalExits()
        self._limits = BrowserTerminalLimits(settings)
        self._gateway: WsGateway | None = None
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        """One launch or stop at a time in a project; projects do not wait for each other."""
        self._launcher = TerminalLauncher(
            settings, execution, approvals, self._manager, self._exits, self._sessions,
            self._output)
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
        """A lost connection must not leave a CLI that is started but not recorded."""
        if not isinstance(raw, dto.PtyCreateParams):
            raise _invalid("Invalid terminal request.")
        task = asyncio.create_task(self._start(principal, raw))
        task.add_done_callback(lambda done: done.cancelled() or done.exception())
        return await asyncio.shield(task)

    async def _start(self, principal: Principal, raw: dto.PtyCreateParams) -> dict[str, object]:
        cols, rows = geometry(raw.cols, raw.rows)
        project = principal.project_id
        async with self._locks[project]:
            if self._closed or (not self._local and self._execution is None):
                raise _invalid("Agent execution is disabled for this daemon.")
            home = await self._resolve(principal, raw.session_id)
            profile = raw.profile_id or home.profile
            if profile and profile in held(project):
                raise _invalid(refusal(profile))
            existing = self._sessions.get((project, raw.session_id))
            if existing is not None and existing.session.master_fd is not None:
                if raw.profile_id not in (None, existing.profile):
                    raise _invalid("Stop the running agent before changing the profile.")
                return existing.status()
            return (await self._launcher.launch(project, home, raw, cols, rows)).status()

    async def status(self, principal: Principal, raw: object) -> dict[str, object]:
        if not isinstance(raw, dto.PtyStatusParams):
            raise _invalid("Invalid terminal status request.")
        home = await self._resolve(principal, raw.session_id)
        entry = self._sessions.get((principal.project_id, raw.session_id))
        if entry is not None:
            return entry.status()
        result = stopped_status(home.profile)
        if raw.unified and home.profile and self._settings.path is not None:
            history = dialog_path(
                self._settings.path, principal.project_id, raw.session_id, home.profile)
            projection = read_dialog_cached(history)
            if projection:
                projection.update({"ready": False, "busy": False, "pending": {}})
                result["dialog"] = projection
        return result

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
        async with self._locks[principal.project_id]:
            entry = self._get(principal, raw.session_id, pty_id(raw.pty_id))
            if entry.running and entry.profile in held(entry.project_id):
                raise _invalid(refusal(entry.profile))
            _ = await self._manager.stop(manager_key((entry.project_id, raw.session_id)))
            return entry.status()

    async def stop_sessions(
        self, project_id: str, session_id: str | None = None, *, forget: bool = True,
    ) -> None:
        """Stop the CLI of one session, or of every session of a project."""
        async with self._locks[project_id]:
            keys = [key for key in self._sessions
                    if key[0] == project_id and session_id in (None, key[1])]
            _ = await asyncio.gather(*(self._manager.stop(manager_key(key)) for key in keys))
            await self._exits.wait(project_id, session_id)
            if forget:
                for key in keys:
                    _ = self._sessions.pop(key, None)

    def busy(self, project_id: str) -> bool:
        """A CLI starts, runs or stops, or the handling of its exit is not finished."""
        lock = self._locks.get(project_id)
        return (lock is not None and lock.locked()) or self._exits.pending(project_id) \
            or any(key[0] == project_id and entry.running
                   for key, entry in self._sessions.items())

    def running_limits(self, principal: Principal, _raw: object) -> tuple[RunningCliLimits, ...]:
        return self._limits.list(principal.project_id, self._sessions.items())

    def write(self, principal: Principal, terminal: UUID, payload: bytes) -> None:
        for entry in self._sessions.values():
            if entry.pty_id == terminal and entry.project_id == principal.project_id:
                if entry.profile in held(entry.project_id):
                    raise _invalid(refusal(entry.profile))
                try:
                    entry.mark_input()
                    entry.session.write_input(payload)
                except PtyError as error:
                    raise _invalid(str(error)) from error
                return

    async def close_before(self, deadline: float) -> None:
        self._closed = True
        _ = await asyncio.gather(
            *(self._manager.stop(manager_key(key)) for key in tuple(self._sessions)))
        await self._exits.finish_before(deadline - _CLOSE_RESERVE_S)
        await servers_stopped(deadline - _CLOSE_RESERVE_S - asyncio.get_running_loop().time())
        await self._limits.close()

    def _get(self, principal: Principal, session_id: str, terminal: UUID) -> BrowserTerminal:
        entry = self._sessions.get((principal.project_id, session_id))
        if entry is None or entry.pty_id != terminal:
            raise _invalid("This terminal is unavailable in the selected session.")
        return entry

    def _output(self, project: str, terminal: UUID, chunk: bytes) -> None:
        if self._gateway is not None:
            for offset in range(0, len(chunk), MAX_PAYLOAD_BYTES):
                frame = PtyFrame(PtyFrameKind.OUTPUT, terminal,
                                 chunk[offset:offset + MAX_PAYLOAD_BYTES])
                _ = self._gateway.publish_pty(frame, project_id=project)
