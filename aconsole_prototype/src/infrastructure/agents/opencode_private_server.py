"""A private OpenCode server for one AConsole tab.

The shared background service never sees the tab's environment, so AConsole
cannot make it ask before shell commands and edits. Each OpenCode tab therefore
gets its own ``opencode serve`` with a known password and a permission overlay
(``OPENCODE_CONFIG_CONTENT``); the TUI joins it with ``--server``. The watcher
then sees and answers every request of the tab.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
from collections.abc import Mapping
from typing import final

from infrastructure.agents.opencode_permission_client import OpenCodePermissions
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap

PERMISSION_OVERLAY = {"permission": {"shell": "ask", "edit": "ask",
                                     "external_directory": "ask", "webfetch": "ask"}}
# For the modes with a default answer: every tool asks, so the policy sees it.
STRICT_OVERLAY = {"permission": {"*": "ask", "todowrite": "allow", "todoread": "allow",
                                 "question": "allow", "plan_enter": "allow",
                                 "plan_exit": "allow", "task": "allow", "skill": "allow"}}
_READY_S = 40.0


@final
class OpenCodeServer:
    def __init__(self, launch: LocalPtyLaunch, *, strict: bool = False,
                 config: Mapping[str, object] | None = None) -> None:
        """``config`` adds the project methods and skills of AConsole to the tab."""
        self.strict = strict
        self._overlay = {**(STRICT_OVERLAY if strict else PERMISSION_OVERLAY), **(config or {})}
        self._launch = launch
        self.port = _free_port()
        self.password = secrets.token_urlsafe(24)
        self.url = f"http://127.0.0.1:{self.port}"
        self._child: asyncio.subprocess.Process | None = None

    def environment(self) -> tuple[tuple[str, str], ...]:
        overlay = os.environ.get("OPENCODE_CONFIG_CONTENT") or json.dumps(self._overlay)
        return (("OPENCODE_SERVER_PASSWORD", self.password),
                ("OPENCODE_CONFIG_CONTENT", overlay))

    def client(self) -> OpenCodePermissions:
        return OpenCodePermissions.direct(self.url, self.password)

    async def start(self) -> bool:
        launch = self._launch
        env = launch.environment()
        env.update(self.environment())
        self._child = await asyncio.create_subprocess_exec(
            *launch.command("serve", "--hostname", "127.0.0.1", "--port", str(self.port),
                            "--log-level", "error", tty=False),
            cwd=launch.cwd, env=env, stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            start_new_session=True,
        )
        client = self.client()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + _READY_S
        while loop.time() < deadline and self._child.returncode is None:
            if await asyncio.to_thread(client.reachable, str(launch.cwd)):
                return True
            await asyncio.sleep(0.3)
        await self.stop()
        return False

    async def stop(self) -> None:
        child, self._child = self._child, None
        if child is not None and child.returncode is None:
            await terminate_and_reap(child)


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        address: tuple[str, int] = probe.getsockname()  # pyright: ignore[reportAny]
        return address[1]
