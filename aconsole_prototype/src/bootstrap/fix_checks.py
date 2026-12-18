"""Find a finding among the current ones, and check a changed copy with its analyzer."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from application.interfaces.outbound.extension_runner_protocol import RunJob, RunOutcome
from application.interfaces.outbound.project_state_protocol import FindingsFilter
from contracts.finding_fix_dto import FixTarget
from domain.analysis.analysis_dto import EnabledCheck, Finding, LocatedFinding
from domain.analysis.analysis_enums import CheckScope, RunState
from domain.analysis.check_keys import matches, readable
from infrastructure.extensions.fix_workcopy import WorkCopy

if TYPE_CHECKING:
    from bootstrap.extension_services import ExtensionServices
    from bootstrap.project_analysis import ProjectAnalysis

type Counts = Counter[tuple[str, str, str]]
"""Findings by path, rule and severity."""

_PER_PATH = 1000
_SETTLE_S = 900.0


async def settle(analysis: ProjectAnalysis) -> bool:
    """Wait until the index saw the files and the checks ran on them."""
    _ = await asyncio.shield(analysis.indexer.refresh(full=False))
    loop = asyncio.get_running_loop()
    end = loop.time() + _SETTLE_S
    await asyncio.sleep(0.1)
    while analysis.busy or not analysis.queue.settled:
        if loop.time() > end:
            return False
        await asyncio.sleep(0.25)
    return True


async def current(analysis: ProjectAnalysis, target: FixTarget) -> LocatedFinding | None:
    """The finding as the newest report gives it; the line may have moved."""
    found = [item for item in await _of_path(analysis, target.extension_id, target.path)
             if item.check_id == target.check_id and item.finding.rule == target.rule]
    same = [item for item in found if item.finding.message == target.message]
    return min(same, key=lambda item: abs(item.finding.line - target.line), default=None)


async def counts(analysis: ProjectAnalysis, check: EnabledCheck, paths: Iterable[str]) -> Counts:
    """Current findings of ``check`` in ``paths``."""
    total: Counts = Counter()
    for path in sorted(set(paths)):
        for item in await _of_path(analysis, check.extension_id, path):
            if item.check_id == check.spec.check_id and item.finding.path == path:
                total[_key(item.finding)] += 1
    return total


async def recheck(
    extensions: ExtensionServices, root: Path, copy: WorkCopy, check: EnabledCheck,
    changed: Iterable[str],
) -> RunOutcome:
    """Run ``check`` on the copy; a project check reads all of it and reports ``changed``."""
    records = await asyncio.to_thread(copy.records)
    spec = check.spec
    touched = tuple(path for path in sorted(set(changed))
                    if path in records and matches(path, spec.files))
    inputs = tuple(record for path, record in records.items() if matches(path, spec.inputs))
    if spec.scope is CheckScope.PROJECT:
        job = RunJob(check, tuple(readable(records, spec.files)), inputs, 0, focus=touched)
    else:
        job = RunJob(check, tuple(records[path] for path in touched), inputs, 0)
    if not job.files:
        return RunOutcome(RunState.SUCCEEDED)
    async with extensions.slots:
        return await extensions.runner(copy.folder, root).run(job)


async def safe_fix(
    extensions: ExtensionServices, root: Path, copy: WorkCopy, check: EnabledCheck, rule: str,
    path: str,
) -> RunOutcome:
    """Ask the extension for its own safe fix of ``rule`` in ``path``."""
    records = await asyncio.to_thread(copy.records)
    inputs = tuple(record for name, record in records.items()
                   if matches(name, check.spec.inputs) and name != path)
    if path not in records:
        return RunOutcome(RunState.FAILED, "The file is not readable")
    job = RunJob(check, (records[path],), inputs, 0, mode="fix", rules=(rule,))
    async with extensions.slots:
        return await extensions.runner(copy.folder, root).run(job)


def verdict(target: FixTarget, before: Counts, after: Iterable[Finding]) -> str:
    """Empty when the finding is gone and no other error came; otherwise why not."""
    now: Counts = Counter(_key(finding) for finding in after)

    def rule_count(table: Counts) -> int:
        return sum(amount for (path, rule, _), amount in table.items()
                   if path == target.path and rule == target.rule)

    def errors(table: Counts) -> int:
        return sum(amount for (_, rule, severity), amount in table.items()
                   if severity == "error" and rule != target.rule)

    if rule_count(now) >= rule_count(before):
        return "The analyzer still reports this finding"
    if errors(now) > errors(before):
        return f"The change brings {errors(now) - errors(before)} new error(s)"
    return ""


def _key(finding: Finding) -> tuple[str, str, str]:
    return finding.path, finding.rule, finding.severity.value


async def _of_path(analysis: ProjectAnalysis, extension: str, path: str) -> list[LocatedFinding]:
    part = await analysis.findings(None, FindingsFilter(path=path, extension=extension),
                                   after=None, limit=_PER_PATH)
    return [item.item for item in part.items if item.item.finding.path == path]
