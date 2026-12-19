"""Run the structured conversation bridge under the existing PTY lifecycle."""

from __future__ import annotations

import asyncio
import sys
import tty
from dataclasses import dataclass
from pathlib import Path
from typing import override

import msgspec

from infrastructure.agents.dialog_state import DialogState
from infrastructure.pty.local_pty_launch import LocalPtyLaunch


@dataclass(frozen=True, slots=True)
class DialogLaunch(LocalPtyLaunch):
    kind: str = ""
    history: Path = Path(".")

    @override
    async def launch(self, slave: int) -> asyncio.subprocess.Process:
        _ = DialogState(self.history, notify=False)
        _ = tty.setraw(slave)
        env = self.environment()
        env["ACONSOLE_DIALOG"] = msgspec.json.encode(
            {
                "kind": self.kind,
                "history": str(self.history),
                "command": self.command(tty=False),
                "args": self.args,
            }
        ).decode()
        root = str(Path(__file__).resolve().parents[2])
        code = (
            "import sys, runpy; sys.path.insert(0, sys.argv[1]); "
            "runpy.run_module('infrastructure.agents.dialog_worker', run_name='__main__')"
        )
        return await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            code,
            root,
            cwd=self.cwd,
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            start_new_session=True,
        )
