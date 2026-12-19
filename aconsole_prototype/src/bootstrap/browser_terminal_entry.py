"""State retained for one CLI process owned by the browser runtime."""

import time
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.dialog_state import read_dialog_cached
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_session import PtySession

type TerminalKey = tuple[str, str]
"""Project id and session id."""

# Output this soon after a keystroke or resize is echo/redraw, not the model.
_QUIET_AFTER_INPUT_S = 0.6
# Working TUIs tick a spinner or timer at least once a second.
_IDLE_AFTER_S = 3.0


def stopped_status(profile: str | None) -> dict[str, object]:
    """The status of a session without a terminal in this daemon."""
    return {"running": False, "profile_id": profile, "pty_id": None, "exit_code": None,
            "project_state": None}


@dataclass(slots=True)
class BrowserTerminal:
    project_id: str
    profile: str
    pty_id: UUID
    session: PtySession
    launch: LocalPtyLaunch | None
    claude: ClaudeQuotaCapture | None = None
    project_state: str = "none"
    """``full`` (methods and skills), ``commands`` (shell only) or ``none``."""
    dialog: Path | None = None
    _last_input: float = 0.0
    _last_output: float = 0.0

    def status(self) -> dict[str, object]:
        child = self.session.child
        result: dict[str, object] = {"pty_id": str(self.pty_id), "profile_id": self.profile,
                "running": self.running, "project_state": self.project_state,
                "exit_code": None if child is None else child.returncode}
        if self.dialog is not None:
            projection = read_dialog_cached(self.dialog)
            if not self.running:
                projection["ready"] = False
                projection["busy"] = False
                projection["pending"] = {}
            result["dialog"] = projection
        return result

    @property
    def running(self) -> bool:
        return self.session.master_fd is not None

    @property
    def busy(self) -> bool:
        """True while the CLI keeps drawing on its own: the model is working on a turn."""
        if self.dialog is not None:
            return self.running and read_dialog_cached(self.dialog).get("busy") is True
        return self.running and time.monotonic() - self._last_output < _IDLE_AFTER_S

    def mark_input(self) -> None:
        self._last_input = time.monotonic()

    def mark_output(self) -> None:
        now = time.monotonic()
        if now - self._last_input > _QUIET_AFTER_INPUT_S:
            self._last_output = now
