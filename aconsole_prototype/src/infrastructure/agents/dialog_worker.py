"""Local bridge. Its stdin accepts only conversation commands, not terminal keystrokes."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from infrastructure.agents.dialog_claude import ClaudeDialog
from infrastructure.agents.dialog_codex import CodexDialog
from infrastructure.agents.dialog_opencode import OpenCodeDialog
from infrastructure.agents.dialog_state import DialogState, items, obj, text


async def main() -> None:
    config = obj(JsonSerializer.loads(os.environ.pop("ACONSOLE_DIALOG")))
    state = DialogState(Path(text(config.get("history"))))
    command = tuple(text(value) for value in items(config.get("command")))
    args = tuple(text(value) for value in items(config.get("args")))
    providers = {"codex": CodexDialog, "claude": ClaudeDialog, "opencode": OpenCodeDialog}
    state.agent_kind = text(config.get("kind"))
    provider = providers[state.agent_kind](state, command, args)
    reader = asyncio.StreamReader(limit=65536)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    try:
        await provider.start()
        state.ready = True
        state.save()
        while state.ready:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=0.5)
            except TimeoutError:
                continue
            if not line:
                break
            try:
                document = obj(JsonSerializer.loads(line.decode()))
                kind = document.get("type")
                if kind == "prompt":
                    await provider.send(
                        text(document.get("id")),
                        text(document.get("text")),
                        text(document.get("model")),
                    )
                elif kind == "interrupt":
                    await provider.interrupt()
                elif kind == "answer":
                    await provider.answer(text(document.get("id")), document.get("value"))
            except (ValueError, OSError, AconsoleError) as error:
                state.error = str(error)[:1000]
                state.save()
    except (ValueError, OSError, TimeoutError, AconsoleError) as error:
        state.ready = False
        state.finish(str(error)[:1000])
    finally:
        transport.close()
        await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
