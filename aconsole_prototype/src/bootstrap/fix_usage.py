"""Bind the provider log of one model run of a fix to the project's token usage.

Claude keeps a transcript per working folder and session; Codex a rollout
found by its thread id. OpenCode ``run`` keeps its sessions in its own server,
which a fix does not start: its totals stay the CLI's own, marked as such.
"""

from __future__ import annotations

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

from bootstrap.usage_collector import UsageCollector
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource
from infrastructure.agents.usage_log_locator import daemon_path
from infrastructure.persistence.fix_usage_reads import UsageTotals, usage_totals
from infrastructure.persistence.project_db_registry import ProjectResources

_UNSAFE = re.compile(r"[^A-Za-z0-9]")


@dataclass(frozen=True, slots=True)
class FixUsage:
    collector: UsageCollector
    resources: ProjectResources

    async def totals(self, provider_session: str) -> UsageTotals:
        def read() -> UsageTotals:
            with self.resources.reads.connection() as connection:
                return usage_totals(connection, self.resources.project_id,
                                    provider_sessions=(provider_session,))

        return await asyncio.to_thread(read)


def claude_transcript(executable: Path, folder: Path, session: str) -> Path:
    """Where Claude Code writes the transcript of ``session`` run in ``folder``."""
    on_host = executable.is_relative_to(Path("/run/host"))
    configured = os.environ.get("CLAUDE_CONFIG_DIR")
    home = daemon_path(configured, on_host=on_host) if configured else Path.home() / ".claude"
    return home / "projects" / _UNSAFE.sub("-", str(folder)) / f"{session}.jsonl"


async def collect(
    collector: UsageCollector, kind: str, executable: Path, folder: Path, session: str,
    usage_session: str,
) -> bool:
    """Read the run's provider log to its end; ``False`` when there is none to read."""
    if not session or kind not in ("claude", "codex"):
        return False
    if kind == "claude":
        source = UsageSource(kind=UsageLogKind.CLAUDE_TRANSCRIPT, provider_session_id=session,
                             session_id=usage_session, executable=str(executable),
                             path=str(claude_transcript(executable, folder, session)))
    else:
        source = UsageSource(kind=UsageLogKind.CODEX_ROLLOUT, provider_session_id=session,
                             session_id=usage_session, executable=str(executable), path=None)
    await collector.bind(source)
    return await collector.sync(source, final_read=True)
