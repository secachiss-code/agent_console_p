"""Run one CLI agent without a terminal, in a fresh session, inside a work copy.

Claude Code runs with ``-p``, Codex with ``exec``, OpenCode with ``run``. The
task goes through stdin, so other users do not see it in the process list. Claude
Code and OpenCode may read and edit files of the copy but run no commands. Codex
has no such switch: it runs commands in its own sandbox, which lets it write only
into the copy and gives it no network. The last words and the token counts come
from the JSON lines of the answer. Every line of stdout and stderr also goes to
``output`` as it comes, for the visible log.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeGuard

from infrastructure.agents.headless_answer import AgentAnswer as AgentAnswer
from infrastructure.agents.headless_answer import dict_of, json_object
from infrastructure.agents.headless_answer import read_answer as read_answer
from infrastructure.agents.headless_answer_lines import AnswerLines
from infrastructure.agents.headless_events import describe
from infrastructure.runtime.process_wait import terminate_and_reap

_CAP = 8 * 1024 * 1024
_LINE = 64 * 1024
_PERMISSION: dict[str, object] = {"permission": {"shell": "deny", "bash": "deny",
                                                 "webfetch": "deny"}}


@dataclass(frozen=True, slots=True)
class AgentLaunch:
    """What the caching policy and the permissions of a fix add to one run."""

    claude_settings: dict[str, object]
    opencode_config: dict[str, object]


def command(
    kind: str, executable: Path, model: str, folder: Path,
    settings: dict[str, object] | None = None,
) -> list[str]:
    """``kind``: ``claude``, ``codex`` or ``opencode``."""
    chosen = ["--model", model] if model else []
    if kind == "claude":
        extra = ["--settings", json.dumps(settings)] if settings else []
        return [str(executable), "-p", "--output-format", "stream-json", "--verbose",
                *chosen, *extra,
                "--permission-mode", "acceptEdits", "--allowedTools", "Read,Edit,Write,Glob,Grep",
                "--disallowedTools", "Bash,WebFetch,WebSearch"]
    if kind == "codex":
        return [str(executable), "exec", "--json", "--skip-git-repo-check", "--sandbox",
                "workspace-write", "-C", str(folder), *chosen, "-"]
    # The shared background service would not see the permissions of this run.
    return [str(executable), "run", "--standalone", "--format", "json", *chosen]


def opencode_config(extra: dict[str, object]) -> str:
    """The caching keys of the launch, merged deeply, with the permissions of a fix on top."""
    return json.dumps(merge(extra, _PERMISSION))


def merge(base: Mapping[str, object], extra: Mapping[str, object]) -> dict[str, object]:
    """``extra`` over ``base``; nested objects are merged, not replaced."""
    found = dict(base)
    for key, value in extra.items():
        old: object = found.get(key)
        found[key] = merge(old, value) if _is_dict(old) and _is_dict(value) else value
    return found


async def run_agent(
    kind: str, executable: Path, model: str, prompt: str, folder: Path, timeout_s: float,
    seen: Callable[[str], None] = lambda _: None,
    output: Callable[[str, str], None] = lambda _kind, _line: None,
    launch: AgentLaunch | None = None,
) -> AgentAnswer:
    """``seen`` gets a short line for every action of the agent while it works; ``output``
    gets ``("out" | "err", line)`` for every line the CLI prints."""
    environment = dict(os.environ)
    if kind == "opencode":
        environment["OPENCODE_CONFIG_CONTENT"] = opencode_config(
            launch.opencode_config if launch else {})
    settings = launch.claude_settings if launch and kind == "claude" else None
    try:
        process = await asyncio.create_subprocess_exec(
            *command(kind, executable, model, folder, settings), cwd=folder,
            env=environment, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True, limit=_CAP)
    except OSError as error:
        return AgentAnswer(False, f"The CLI did not start: {error}")
    said_last = AnswerLines(_CAP)
    errors: list[str] = []
    seen_ids: dict[str, str] = {}

    async def read_out() -> None:
        async for line in _lines(process.stdout):
            output("out", line[:_LINE])
            event = json_object(line)
            if event is None:
                continue
            said_last.add(event, line)
            _identify(event, seen_ids)
            said = describe(event)
            if said:
                seen(said)

    async def read_err() -> None:
        async for line in _lines(process.stderr):
            if line.strip():
                errors[:] = [line[:_LINE]]
            output("err", line[:_LINE])

    async def follow() -> None:
        _ = await asyncio.gather(_give(process.stdin, prompt), read_out(), read_err())
        _ = await process.wait()

    try:
        async with asyncio.timeout(timeout_s):
            await follow()
    except TimeoutError:
        await terminate_and_reap(process)
        return AgentAnswer(False, f"The agent did not finish in {int(timeout_s)} s")
    except BaseException:
        await terminate_and_reap(process)
        raise
    answer = replace(read_answer(said_last.text()), session=seen_ids.get("session", ""),
                     model=seen_ids.get("model", ""), exit_code=process.returncode)
    if process.returncode != 0:
        reason = errors[-1][:300] if errors else answer.text[:300]
        return replace(answer, ok=False,
                       text=f"The agent exited with {process.returncode}: {reason}")
    return answer


async def _give(stdin: asyncio.StreamWriter | None, prompt: str) -> None:
    if stdin is None:
        return
    # A CLI that stops early closes its end; its exit code tells why.
    with contextlib.suppress(ConnectionError):
        stdin.write(prompt.encode())
        await stdin.drain()
    with contextlib.suppress(ConnectionError):
        stdin.close()
        await stdin.wait_closed()


async def _lines(stream: asyncio.StreamReader | None) -> AsyncIterator[str]:
    """Whole lines; one longer than the buffer is left out, the next are still read."""
    while stream is not None:
        try:
            raw = await stream.readline()
        except ValueError:
            continue
        if not raw:
            return
        yield raw.decode("utf-8", "replace").rstrip("\n")


def _identify(event: dict[str, object], found: dict[str, str]) -> None:
    """The session id and model a CLI names in its first events."""
    part = dict_of(event.get("part")) or {}
    session = event.get("session_id") or event.get("thread_id") or event.get("sessionID") \
        or part.get("sessionID")
    if isinstance(session, str) and session and "session" not in found:
        found["session"] = session
    model = event.get("model") if event.get("type") == "system" else part.get("modelID")
    if isinstance(model, str) and model and "model" not in found:
        found["model"] = model


def _is_dict(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)
