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
from infrastructure.agents.dialog_state import DialogState
from infrastructure.agents.dialog_values import items, obj, text


async def main() -> None:
    config = obj(JsonSerializer.loads(os.environ.pop("ACONSOLE_DIALOG")))
    state = DialogState(Path(text(config.get("history"))))
    command = tuple(text(value) for value in items(config.get("command")))
    args = tuple(text(value) for value in items(config.get("args")))
    providers = {"codex": CodexDialog, "claude": ClaudeDialog, "opencode": OpenCodeDialog}
    state.agent_kind = text(config.get("kind"))
    provider = providers[state.agent_kind](state, command, args)
    # A pasted document is one line: the limit is the size of a message, not of a keystroke.
    reader = asyncio.StreamReader(limit=16 * 1024 * 1024)
    transport, _ = await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )
    try:
        await provider.start()
        # A CLI that exited at once (bad arguments, no login) leaves nothing to talk to.
        state.ready = provider.alive()
        state.save()
        while state.ready:
            try:
                line = await asyncio.wait_for(reader.readline(), timeout=0.5)
            except TimeoutError:
                continue
            except ValueError:
                state.error = "Сообщение слишком длинное"
                state.save()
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
                        text(document.get("effort")) if "effort" in document else None,
                        text(document.get("mode")),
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
        # The reason the CLI gave (its stderr) outranks an empty TimeoutError.
        state.finish(state.error or str(error)[:1000] or type(error).__name__)
    finally:
        transport.close()
        await provider.close()


if __name__ == "__main__":
    asyncio.run(main())
