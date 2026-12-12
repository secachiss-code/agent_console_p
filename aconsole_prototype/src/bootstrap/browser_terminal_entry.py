"""State retained for one CLI process owned by the browser runtime."""

import time
from dataclasses import dataclass
from uuid import UUID

from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_session import PtySession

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
