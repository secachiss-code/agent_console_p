"""State retained for one CLI process owned by the browser runtime."""

import time
from dataclasses import dataclass, field
from uuid import UUID

from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageLogSource
from infrastructure.agents.usage_log_locator import codex_rollout
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_session import PtySession

_CODEX_LOOKUP_S = 10.0
# Output this soon after a keystroke or resize is echo/redraw, not the model.
_QUIET_AFTER_INPUT_S = 0.6
# Working TUIs tick a spinner or timer at least once a second.
_IDLE_AFTER_S = 3.0


@dataclass(slots=True)
class BrowserTerminal:
    project_id: str
    profile: str
    pty_id: UUID
    session: PtySession
    launch: LocalPtyLaunch | None
    claude: ClaudeQuotaCapture | None = None
    started_at: float = field(default_factory=time.time)
    usage: tuple[UsageLogSource, ...] = ()
    _looked_up_at: float = 0.0
    _last_input: float = 0.0
    _last_output: float = 0.0

    def status(self) -> dict[str, object]:
        child = self.session.child
        return {"pty_id": str(self.pty_id), "profile_id": self.profile,
                "running": self.running, "exit_code": None if child is None else child.returncode}

    @property
    def running(self) -> bool:
        return self.session.master_fd is not None

    @property
    def busy(self) -> bool:
        """True while the CLI keeps drawing on its own: the model is working on a turn."""
        return self.running and time.monotonic() - self._last_output < _IDLE_AFTER_S

    def mark_input(self) -> None:
        self._last_input = time.monotonic()

    def mark_output(self) -> None:
        now = time.monotonic()
        if now - self._last_input > _QUIET_AFTER_INPUT_S:
            self._last_output = now

    def usage_sources(self, session_id: str, claimed: frozenset[str]) -> tuple[UsageLogSource, ...]:
        """Return the provider logs of this process, looking them up when still unknown."""
        if self.claude is not None:
            path = self.claude.transcript()
            if path is not None:
                source = UsageLogSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, path=path,
                                        session_id=session_id)
                if source not in self.usage:
                    self.usage = (*self.usage, source)
        elif (self.launch is not None and self.launch.executable.stem.lower() == "codex"
              and not self.usage and time.time() - self._looked_up_at >= _CODEX_LOOKUP_S):
            self._looked_up_at = time.time()
            path = codex_rollout(self.launch, self.started_at, claimed)
            if path is not None:
                self.usage = (UsageLogSource(kind=UsageLogKind.CODEX_ROLLOUT, path=path,
                                             session_id=session_id),)
        return self.usage

    async def close_capture_on_exit(self) -> None:
        if self.claude is not None:
            try:
                _ = await self.session.wait_closed()
            finally:
                self.claude.close()
