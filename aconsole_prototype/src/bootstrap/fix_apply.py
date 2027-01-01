"""Check a changed copy, decide whether it may apply, apply it, confirm it on the project.

The copy's check is not the project's: after the change is written, the
index and the checks run on the project, and only a fresh report without the
finding confirms it. Until then the fix is «applied, waiting for the check».
"""

from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path
from typing import final

import msgspec

from bootstrap import fix_checks as checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.fix_steps import FixSteps
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem, FixVerify
from domain.analysis.analysis_dto import EnabledCheck
from domain.analysis.analysis_enums import RunState
from infrastructure.extensions.fix_patch import apply_changes
from infrastructure.extensions.fix_workcopy import WorkCopy
from infrastructure.persistence.fix_history import FixHistory

REVIEW_MODEL, AUTO_SINGLE, ALWAYS_REVIEW = "review_model", "auto_single", "always_review"
POLICIES = (REVIEW_MODEL, AUTO_SINGLE, ALWAYS_REVIEW)


@final
class FixApply:
    def __init__(
        self, root: Path, analysis: ProjectAnalysis, extensions: ExtensionServices,
        history: FixHistory, steps: FixSteps,
    ) -> None:
        self._root = root
        self._analysis = analysis
        self._extensions = extensions
        self._history = history
        self._steps = steps
        self._lock = asyncio.Lock()
        """One change is written into the project at a time."""

    def keep_answer(self, item: FixItem, text: str) -> None:
        self._history.keep_text(item.fix_id, "answer", text)

    async def finish(self, item: FixItem, check: EnabledCheck, copy: WorkCopy, words: str, *,
                     by_model: bool) -> FixItem:
        steps = self._steps
        changes = await asyncio.to_thread(copy.changes)
        if not changes:
            return steps.end(item, "failed", words[:300] or "Файлы не изменились")
        files = tuple(sorted(changes))
        self._history.keep_text(item.fix_id, "diff", copy.diff(changes))
        self._history.keep_text(item.fix_id, "patch", copy.patch(changes).decode())
        item = steps.step(msgspec.structs.replace(item, files=files), "verify")
        before = await checks.counts(self._analysis, check, (*files, item.target.path))
        outcome = await checks.recheck(self._extensions, self._root, copy, check, files)
        if outcome.state is not RunState.SUCCEEDED:
            return steps.end(item, "failed", f"Проверка копии не удалась: {outcome.reason}")
        after: Counter[tuple[str, str, str]] = Counter(
            (finding.path, finding.rule, finding.severity.value)
            for finding in outcome.report.findings)
        item = msgspec.structs.replace(item, check=FixVerify(
            rule_before=_rule(item, before), rule_after=_rule(item, after),
            errors_before=_errors(item, before), errors_after=_errors(item, after)))
        problem = checks.verdict(item.target, before, outcome.report.findings)
        if problem:
            return steps.end(item, "failed", _russian(problem))
        item = msgspec.structs.replace(item, verified=True)
        several = len(files) > 1
        unusual = any(changes[path] is None or copy.made(path) for path in files)
        policy = item.apply or REVIEW_MODEL
        if several:
            return steps.end(item, "review", "Изменено несколько файлов — нужно решение")
        if unusual:
            return steps.end(item, "review", "Файл создан или удалён — нужно решение")
        if policy == ALWAYS_REVIEW or (policy == REVIEW_MODEL and by_model):
            return steps.end(item, "review", "Изменения агента ждут просмотра")
        return await self.apply(item)

    async def apply(self, item: FixItem) -> FixItem:
        """Write the saved change into the project, if its files did not move on."""
        patch = self._history.text(item.fix_id, "patch")
        if not patch:
            return self._steps.end(item, "failed", "Изменение не сохранилось")
        item = self._steps.step(item, "apply")
        async with self._lock:
            done = await asyncio.to_thread(apply_changes, self._root, patch.encode())
        if done.state == "conflict":
            return self._steps.end(item, "conflict", done.reason)
        if done.state == "failed":
            return self._steps.end(item, "failed", done.reason)
        _ = self._analysis.indexer.refresh(full=False)
        if done.state == "partial":
            return self._steps.end(item, "applied_unconfirmed",
                                   f"{done.reason}; записаны: {', '.join(done.written)}")
        return self._steps.end(item, "applied_pending_check",
                               "Записано в проект; жду проверку анализатором")

    async def confirm(self, item: FixItem) -> FixItem:
        """After the checks caught up: is the finding gone from the project's report?"""
        target = item.target
        check = self._analysis.queue.checks.get((target.extension_id, target.check_id))
        if check is None:
            return self._unconfirmed(item, "Проверка выключена; подтвердить нельзя")
        now = await checks.counts(self._analysis, check, (target.path,))
        count = _rule(item, now)
        known = item.check
        gone = await checks.current(self._analysis, target) is None
        if gone or (known is not None and count < known.rule_before):
            return self._steps.end(
                msgspec.structs.replace(item, check=_confirmed(known, "yes")), "applied",
                "Исправлено: свежая проверка проекта подтвердила")
        return self._unconfirmed(item, "Анализатор проекта всё ещё сообщает это замечание")

    def _unconfirmed(self, item: FixItem, reason: str) -> FixItem:
        return self._steps.end(msgspec.structs.replace(item, check=_confirmed(item.check, "no")),
                               "applied_unconfirmed", reason)


def _confirmed(known: FixVerify | None, value: str) -> FixVerify | None:
    return None if known is None else msgspec.structs.replace(known, confirmed=value)


def _rule(item: FixItem, table: Counter[tuple[str, str, str]]) -> int:
    return sum(amount for (path, rule, _), amount in table.items()
               if path == item.target.path and rule == item.target.rule)


def _errors(item: FixItem, table: Counter[tuple[str, str, str]]) -> int:
    return sum(amount for (_, rule, severity), amount in table.items()
               if severity == "error" and rule != item.target.rule)


def _russian(problem: str) -> str:
    if problem.startswith("The analyzer still"):
        return "Анализатор всё ещё сообщает это замечание на копии"
    return problem.replace("The change brings", "Изменение добавляет").replace(
        "new error(s)", "новых ошибок")
