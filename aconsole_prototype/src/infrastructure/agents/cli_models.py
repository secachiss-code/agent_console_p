"""The models a registered CLI can use, as the CLI itself reports them.

OpenCode lists the models of the providers the person connected (``opencode
models``); Codex answers ``model/list`` of its stdio App Server; Claude Code
has no listing, so its documented aliases are offered and marked as such.
Nothing here starts a generation, signs in or reads a key.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import msgspec

from core.errors.aconsole_error import AconsoleError
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from infrastructure.agents.cli_models_dto import Catalog, Model
from infrastructure.pty.local_pty_launch import LocalPtyLaunch
from infrastructure.runtime.process_wait import terminate_and_reap

_TIMEOUT_S = 25.0
_PAGES = 20
_OPENCODE_MODEL = re.compile(r"^([\w.@-]+)/(\S+)$")
_CLAUDE = (("sonnet", "Sonnet (псевдоним)"), ("opus", "Opus (псевдоним)"),
           ("haiku", "Haiku (псевдоним)"), ("opusplan", "Opus для плана, Sonnet для работы"))


async def list_models(kind: str, executable: Path, cwd: Path) -> Catalog:
    if not executable.is_file():
        return Catalog("no_cli", reason=f"CLI не найден: {executable}")
    launch = LocalPtyLaunch(cwd, executable)
    try:
        async with asyncio.timeout(_TIMEOUT_S):
            if kind == "opencode":
                return await _opencode(launch)
            if kind == "codex":
                return await _codex(launch)
    except TimeoutError:
        return Catalog("unavailable", reason="CLI не ответил вовремя")
    except (OSError, ValueError, AconsoleError) as error:
        return Catalog("unavailable", reason=str(error)[:300])
    if kind == "claude":
        return Catalog("aliases", tuple(Model(name, title, "anthropic") for name, title in _CLAUDE),
                       "Claude Code не сообщает список моделей; доступны псевдонимы и точное имя")
    return Catalog("unavailable", reason="Этот CLI не умеет сообщать модели")


def parse_opencode(output: str) -> tuple[Model, ...]:
    found: list[Model] = []
    for line in output.splitlines():
        match = _OPENCODE_MODEL.match(line.strip())
        if match:
            found.append(Model(match.group(0), match.group(2), match.group(1)))
    return tuple(found)


async def _opencode(launch: LocalPtyLaunch) -> Catalog:
    child = await asyncio.create_subprocess_exec(
        *launch.command("models", tty=False), cwd=launch.cwd, env=launch.environment(),
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    try:
        out, err = await child.communicate()
    finally:
        await terminate_and_reap(child)
    models = parse_opencode(out.decode("utf-8", "replace"))
    if models:
        return Catalog("ok", models)
    if child.returncode:
        tail = err.decode("utf-8", "replace").strip().splitlines()
        return Catalog("unavailable", reason=(tail[-1] if tail else "ошибка CLI")[:300])
    return Catalog("no_provider", reason="В OpenCode не подключён ни один провайдер")


async def _codex(launch: LocalPtyLaunch) -> Catalog:
    child = await asyncio.create_subprocess_exec(
        *launch.command("app-server", tty=False), cwd=launch.cwd, env=launch.environment(),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, start_new_session=True)
    try:
        if child.stdin is None or child.stdout is None:
            return Catalog("unavailable", reason="App Server не открыл каналы")
        _send(child.stdin, {"id": 1, "method": "initialize", "params": {
            "clientInfo": {"name": "aconsole", "title": "AConsole", "version": "0.2"}}})
        if await _response(child.stdout, 1) is None:
            return Catalog("unavailable", reason="App Server не ответил на initialize")
        _send(child.stdin, {"method": "initialized"})
        models: list[Model] = []
        cursor: JsonValue = None
        for page in range(_PAGES):
            params: dict[str, JsonValue] = {} if cursor is None else {"cursor": cursor}
            _send(child.stdin, {"id": 2 + page, "method": "model/list", "params": params})
            result = await _response(child.stdout, 2 + page)
            if result is None:
                return Catalog("unavailable", reason="App Server не ответил на model/list")
            models.extend(_codex_models(result))
            cursor = result.get("nextCursor")
            if not isinstance(cursor, str) or not cursor:
                break
        return Catalog("ok" if models else "empty", tuple(models))
    finally:
        await terminate_and_reap(child)


def _codex_models(result: dict[str, JsonValue]) -> list[Model]:
    found: list[Model] = []
    data = result.get("data", result.get("items"))
    for entry in data if isinstance(data, list) else []:
        if not isinstance(entry, dict):
            continue
        ident = entry.get("model") or entry.get("id")
        if not isinstance(ident, str) or not ident:
            continue
        title = entry.get("displayName")
        found.append(Model(ident, title if isinstance(title, str) else "", "openai",
                           entry.get("isDefault") is True))
    return found


def _send(stdin: asyncio.StreamWriter, message: dict[str, JsonValue]) -> None:
    stdin.write(msgspec.json.encode(message) + b"\n")


async def _response(stdout: asyncio.StreamReader, ident: int) -> dict[str, JsonValue] | None:
    while line := await stdout.readline():
        packet = JsonSerializer.loads(line.decode("utf-8", "replace"))
        if isinstance(packet, dict) and packet.get("id") == ident:
            if "error" in packet:
                return None
            result = packet.get("result")
            return result if isinstance(result, dict) else {}
    return None
