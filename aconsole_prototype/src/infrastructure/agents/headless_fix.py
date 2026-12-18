"""Run one CLI agent without a terminal, in a fresh session, inside a work copy.

Claude Code runs with ``-p``, Codex with ``exec``, OpenCode with ``run``. Each
may read and edit files of the copy, never run commands, and answers in JSON
lines from which the last words and the token counts are taken.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from infrastructure.runtime.process_wait import collect_process

_CAP = 8 * 1024 * 1024
_OPENCODE = json.dumps({"permission": {"shell": "deny", "bash": "deny", "webfetch": "deny"}})


@dataclass(frozen=True, slots=True)
class AgentAnswer:
    ok: bool
    text: str
    """The agent's last words, or the reason it failed."""
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0
    cost_usd: float = 0.0


def command(kind: str, executable: Path, model: str, prompt: str, folder: Path) -> list[str]:
    """``kind``: ``claude``, ``codex`` or ``opencode``."""
    chosen = ["--model", model] if model else []
    if kind == "claude":
        return [str(executable), "-p", prompt, "--output-format", "json", *chosen,
                "--permission-mode", "acceptEdits", "--allowedTools", "Read,Edit,Write,Glob,Grep",
                "--disallowedTools", "Bash,WebFetch,WebSearch"]
    if kind == "codex":
        return [str(executable), "exec", "--json", "--skip-git-repo-check", "--sandbox",
                "workspace-write", "-C", str(folder), *chosen, prompt]
    return [str(executable), "run", "--format", "json", *chosen, prompt]


async def run_agent(
    kind: str, executable: Path, model: str, prompt: str, folder: Path, timeout_s: float,
) -> AgentAnswer:
    environment = {**os.environ, "OPENCODE_CONFIG_CONTENT": _OPENCODE} if kind == "opencode" \
        else dict(os.environ)
    process = await asyncio.create_subprocess_exec(
        *command(kind, executable, model, prompt, folder), cwd=folder, env=environment,
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE, start_new_session=True)
    now = asyncio.get_running_loop().time
    result = await collect_process(process, deadline=now() + timeout_s, cap=_CAP)
    if result.timed_out:
        return AgentAnswer(False, f"The agent did not finish in {int(timeout_s)} s")
    answer = read_answer(result.stdout.decode("utf-8", "replace"))
    if result.exit_code != 0:
        tail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        reason = tail[-1][:300] if tail else answer.text[:300]
        return AgentAnswer(False, f"The agent exited with {result.exit_code}: {reason}",
                           answer.tokens_in, answer.tokens_out, answer.tokens_cached,
                           answer.cost_usd)
    return answer


def read_answer(output: str) -> AgentAnswer:
    """Take the words and the usage from the JSON or JSON lines a CLI printed."""
    text, ok = "", True
    tokens = [0, 0, 0]
    cost = 0.0
    for line in output.splitlines():
        event = _object(line)
        if event is None:
            continue
        kind = event.get("type")
        part = _dict(event.get("part")) or {}
        item = _dict(event.get("item")) or {}
        usage = _dict(event.get("usage")) or _dict(part.get("tokens"))
        if kind == "result":  # Claude Code
            text, ok = str(event.get("result", "")), event.get("is_error") is not True
            cost += _number(event.get("total_cost_usd"))
        elif kind == "item.completed" and item.get("type") == "agent_message":  # Codex
            text = str(item.get("text", ""))
        elif kind == "text" and part.get("text"):  # OpenCode
            text = str(part.get("text"))
        elif kind in ("error", "turn.failed"):
            text, ok = str(event.get("message") or event.get("error") or line)[:500], False
        if kind == "step_finish":
            cost += _number(part.get("cost"))
        if usage is not None and kind in ("result", "turn.completed", "step_finish"):
            cache = _dict(usage.get("cache")) or {}
            tokens[0] += int(_number(usage.get("input_tokens", usage.get("input"))))
            tokens[1] += int(_number(usage.get("output_tokens", usage.get("output"))))
            tokens[2] += int(_number(usage.get("cache_read_input_tokens"))
                             + _number(usage.get("cached_input_tokens"))
                             + _number(cache.get("read")))
    return AgentAnswer(ok, text.strip()[-4000:], tokens[0], tokens[1], tokens[2], cost)


def _object(line: str) -> dict[str, object] | None:
    try:
        decoded: object = json.loads(line)  # pyright: ignore[reportAny]
    except ValueError:
        return None
    return _dict(decoded)


def _dict(value: object) -> dict[str, object] | None:
    return value if _is_dict(value) else None


def _is_dict(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0
