"""What the installed CLI of a profile offers for caching: its kind and version.

``<executable> --version`` runs once per executable file and modification
time, with a short timeout; a CLI that does not answer has an unknown version.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path

from application.use_cases.cache_policy import Capability, parse_version
from infrastructure.agents.approval_hook_launch import agent_kind

_TIMEOUT = 5.0
_known: dict[tuple[str, int], Capability] = {}


async def capability(executable: Path | None, profile: str) -> Capability:
    if executable is None:
        return Capability(kind="")
    kind = agent_kind(executable, profile) or ""
    try:
        stamp = executable.stat().st_mtime_ns
    except OSError:
        return Capability(kind=kind)
    key = (str(executable), stamp)
    if key not in _known:
        text = await _version(executable)
        _known[key] = Capability(kind=kind, version=parse_version(text),
                                 version_text=text.strip()[:80])
    found = _known[key]
    return found if found.kind == kind else Capability(kind, found.version, found.version_text)


async def _version(executable: Path) -> str:
    try:
        process = await asyncio.create_subprocess_exec(
            str(executable), "--version", stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return ""
    try:
        out, _ = await asyncio.wait_for(process.communicate(), _TIMEOUT)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        _ = await process.wait()
        return ""
    return out.decode("utf-8", "replace")
