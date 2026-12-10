"""Mark AConsole's own Codex hooks as trusted before the first launch.

Codex runs a hook from ``-c`` overrides only after a person trusted its exact
command (``hooks.state.<key>.trusted_hash`` in the user config). AConsole asks
Codex itself, through ``codex app-server``, for the hooks of the launch and
trusts only the ones that carry the AConsole marker. The result is cached for
the daemon's lifetime; the hash changes only when the hook script changes.
"""

from __future__ import annotations

import asyncio
import json
from typing import final

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.approval_hook_launch import HOOK_MARKER
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap

_trusted: set[tuple[str, tuple[str, ...]]] = set()


async def ensure_codex_trust(launch: LocalPtyLaunch, hook_args: tuple[str, ...]) -> bool:
    key = (str(launch.executable), hook_args)
    if key in _trusted:
        return True
    try:
        async with asyncio.timeout(40):
            trusted = await _trust(launch, hook_args)
    except (OSError, TimeoutError, ValueError):
        return False
    if trusted:
        _trusted.add(key)
    return trusted


async def _trust(launch: LocalPtyLaunch, hook_args: tuple[str, ...]) -> bool:
    child = await asyncio.create_subprocess_exec(
        *launch.command("app-server", *hook_args, tty=False), cwd=launch.cwd,
        env=launch.environment(), stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        start_new_session=True, limit=16 * 1024 * 1024,
    )
    try:
        rpc = _Rpc(child)
        _ = await rpc.call("initialize", {"clientInfo": {"name": "aconsole", "version": "0"}})
        rpc.notify("initialized")
        listed = await rpc.call("hooks/list", {"cwds": [str(launch.cwd)]})
        edits: list[JsonValue] = [
            {"keyPath": f"hooks.state.{json.dumps(hook['key'])}.trusted_hash",
             "value": hook.get("currentHash"), "mergeStrategy": "replace"}
                 for hook in _hooks(listed)
                 if HOOK_MARKER in str(hook.get("command", ""))
                 and hook.get("trustStatus") != "trusted"]
        if edits:
            written = await rpc.call("config/batchWrite", {"edits": edits})
            if not isinstance(written, dict) or written.get("status") != "ok":
                return False
        return True
    finally:
        await terminate_and_reap(child)


def _hooks(listed: JsonValue) -> list[dict[str, JsonValue]]:
    data = listed.get("data") if isinstance(listed, dict) else None
    found: list[dict[str, JsonValue]] = []
    for entry in data if isinstance(data, list) else []:
        hooks = entry.get("hooks") if isinstance(entry, dict) else None
        for hook in hooks if isinstance(hooks, list) else []:
            if isinstance(hook, dict) and isinstance(hook.get("key"), str):
                found.append(hook)
    return found


@final
class _Rpc:
    def __init__(self, child: asyncio.subprocess.Process) -> None:
        if child.stdin is None or child.stdout is None:
            raise OSError("codex app-server has no pipes")
        self._writer: asyncio.StreamWriter = child.stdin
        self._reader: asyncio.StreamReader = child.stdout
        self._next = 0

    def notify(self, method: str) -> None:
        self._writer.write(json.dumps({"method": method}).encode() + b"\n")

    async def call(self, method: str, params: JsonValue) -> JsonValue:
        self._next += 1
        ident = self._next
        self._writer.write(json.dumps({"id": ident, "method": method, "params": params})
                           .encode() + b"\n")
        await self._writer.drain()
        while True:
            line = await self._reader.readline()
            if not line:
                raise OSError("codex app-server closed")
            try:
                message = JsonSerializer.loads(line.decode("utf-8"))
            except AconsoleError, UnicodeDecodeError:
                continue
            if isinstance(message, dict) and message.get("id") == ident:
                if "error" in message:
                    raise ValueError(str(message.get("error")))
                return message.get("result")
