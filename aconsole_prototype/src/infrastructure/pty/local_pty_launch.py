"""Launch a registered CLI as the local user with a controlling terminal."""

from __future__ import annotations

import asyncio
import os
import sys
from dataclasses import dataclass
from pathlib import Path

_HOST_ROOT = Path("/run/host")
_HOST_SPAWN = Path("/usr/bin/host-spawn")


def local_path(path: Path) -> Path:
    """Map a container-side /run/host path back to the host when running on the host."""
    if path.is_relative_to(_HOST_ROOT) and not _HOST_ROOT.is_dir():
        return Path("/") / path.relative_to(_HOST_ROOT)
    return path


@dataclass(frozen=True, slots=True)
class LocalPtyLaunch:
    cwd: Path
    executable: Path
    args: tuple[str, ...] = ()
    extra_env: tuple[tuple[str, str], ...] = ()

    async def launch(self, slave: int) -> asyncio.subprocess.Process:
        helper = Path(__file__).with_name("local_terminal_child.py")
        return await asyncio.create_subprocess_exec(
            sys.executable, "-I", str(helper), *self.command(*self.args),
            cwd=self.cwd, env=self.environment(), stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True,
        )

    @property
    def on_host(self) -> bool:
        return self.executable.is_relative_to(_HOST_ROOT)

    def environment(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("ACONSOLE_", "PYTHON"))}
        env["TERM"] = "xterm-256color"
        env.update(self.extra_env)
        if self.on_host:
            host_bus = _HOST_ROOT / "run" / "user" / str(os.getuid()) / "bus"
            if host_bus.is_socket():
                env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={host_bus}"
        return env

    def command(self, *args: str, tty: bool = True) -> tuple[str, ...]:
        if not self.on_host:
            return (str(self.executable), *args)
        if not _HOST_SPAWN.is_file():
            raise OSError("The host launcher is unavailable for this agent.")
        cwd = self.cwd
        if cwd.is_relative_to(_HOST_ROOT):
            cwd = Path("/") / cwd.relative_to(_HOST_ROOT)
        executable = Path("/") / self.executable.relative_to(_HOST_ROOT)
        return (str(_HOST_SPAWN), "-pty" if tty else "-no-pty", "-cwd", str(cwd),
                str(executable), *args)
