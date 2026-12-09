"""State retained for one CLI process owned by the browser runtime."""

from dataclasses import dataclass
from uuid import UUID

from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.pty.pty_session import PtySession


@dataclass(slots=True)
class BrowserTerminal:
    project_id: str
    profile: str
    pty_id: UUID
    session: PtySession
    launch: LocalPtyLaunch | None
    claude: ClaudeQuotaCapture | None = None

    def status(self) -> dict[str, object]:
        child = self.session.child
        return {"pty_id": str(self.pty_id), "profile_id": self.profile,
                "running": self.running, "exit_code": None if child is None else child.returncode}

    @property
    def running(self) -> bool:
        return self.session.master_fd is not None

    async def close_capture_on_exit(self) -> None:
        if self.claude is not None:
            try:
                _ = await self.session.wait_closed()
            finally:
                self.claude.close()
