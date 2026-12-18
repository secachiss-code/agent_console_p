"""Make one fix: check the finding, fix a private copy, check the copy, apply.

A safe fix of the extension costs no tokens and comes first. A model works in
its own new CLI session on a copy of the indexed files. Only a copy in which
the analyzer no longer reports the finding, and reports no new error, goes
back into the project; a change of several files waits for the person.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final

import msgspec

from bootstrap import fix_checks as checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.fix_agent_dto import Agent
from bootstrap.fix_prompt import fix_prompt
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem
from domain.analysis.analysis_dto import EnabledCheck
from domain.analysis.analysis_enums import RunState
from domain.analysis.check_keys import matches
from infrastructure.agents.headless_fix import run_agent
from infrastructure.extensions.fix_patch import apply_patch
from infrastructure.extensions.fix_workcopy import WorkCopy
from infrastructure.persistence.fix_history import FixHistory

_AGENT_S = 900.0


@final
class FixWorker:
    """``show`` saves and announces every new state of the item."""

    def __init__(
        self, root: Path, analysis: ProjectAnalysis, extensions: ExtensionServices,
        history: FixHistory, show: Callable[[FixItem | None], None],
        settled: Callable[[], Awaitable[None]],
    ) -> None:
        """``settled`` runs each time the checks caught up with the files."""
        self._root = root
        self._analysis = analysis
        self._extensions = extensions
        self._history = history
        self._show = show
        self._settled = settled
        self.activity: deque[str] = deque(maxlen=12)
        """What the agent of the running fix did last, newest last."""

    async def run(self, item: FixItem, agent: Agent | None) -> FixItem:
        self.activity.clear()
        item = self._step(item, "check", "Жду свежую проверку")
        if not await checks.settle(self._analysis):
            return self._end(item, "failed", "Проверки не закончились вовремя")
        await self._settled()
        target = item.target
        check = self._analysis.queue.checks.get((target.extension_id, target.check_id))
        if check is None:
            return self._end(item, "failed", "Эта проверка выключена для проекта")
        found = await checks.current(self._analysis, target)
        if found is None:
            return self._end(item, "skipped", "Замечания уже нет")
        line = found.finding.line
        if item.method in ("auto", "smart") and check.spec.fixes:
            done = await self._safe(item, check)
            if done is not None:
                return done
        elif item.method == "auto":
            return self._end(item, "failed", "Расширение не исправляет само; выберите модель")
        if agent is None:
            return self._end(item, "failed", "Безопасного исправления нет; выберите CLI")
        return await self._model(item, check, agent, line)

    async def _safe(self, item: FixItem, check: EnabledCheck) -> FixItem | None:
        """The end of the item, or ``None`` when a model should try."""
        item = self._step(item, "safe", "Безопасное исправление расширения")
        inputs = [path for path in self._analysis.queue.files
                  if matches(path, check.spec.inputs)]
        copy = await asyncio.to_thread(WorkCopy, self._root, [item.target.path, *inputs])
        try:
            outcome = await checks.safe_fix(self._extensions, self._root, copy, check,
                                            item.target.rule, item.target.path)
            if outcome.state is not RunState.SUCCEEDED:
                return self._end(item, "failed", outcome.reason or "Исправление не удалось")
            if not outcome.edits:
                return None if item.method == "smart" else self._end(
                    item, "failed", "У правила нет безопасного исправления")
            copy.write(outcome.edits)
            return await self._finish(item, check, copy, "")
        finally:
            await asyncio.to_thread(copy.close)

    async def _model(self, item: FixItem, check: EnabledCheck, agent: Agent, line: int) -> FixItem:
        item = self._step(item, "copy", "Готовлю копию проекта")
        item = msgspec.structs.replace(item, method="model")
        copy = await asyncio.to_thread(WorkCopy, self._root, list(self._analysis.queue.files))
        try:
            details = await self._analysis.file(None, item.target.path)
            prompt = fix_prompt(item.target, copy.folder, line, details.links, details.symbols)
            item = self._step(item, "model", f"Модель работает: {agent.kind}")
            answer = await run_agent(agent.kind, agent.executable, item.model, prompt,
                                     copy.folder, _AGENT_S, self._seen)
            self._history.keep_text(item.fix_id, "answer", answer.text)
            item = msgspec.structs.replace(
                item, tokens_in=answer.tokens_in, tokens_out=answer.tokens_out,
                tokens_cached=answer.tokens_cached, cost_usd=answer.cost_usd)
            if not answer.ok:
                return self._end(item, "failed", answer.text or "Агент завершился с ошибкой")
            return await self._finish(item, check, copy, answer.text)
        finally:
            await asyncio.to_thread(copy.close)

    async def _finish(self, item: FixItem, check: EnabledCheck, copy: WorkCopy,
                      words: str) -> FixItem:
        changes = await asyncio.to_thread(copy.changes)
        if not changes:
            return self._end(item, "failed", words[:300] or "Файлы не изменились")
        files = tuple(sorted(changes))
        self._history.keep_text(item.fix_id, "diff", copy.diff(changes))
        self._history.keep_text(item.fix_id, "patch", copy.patch(changes).decode())
        item = self._step(msgspec.structs.replace(item, files=files), "verify",
                          "Повторная проверка анализатором")
        before = await checks.counts(self._analysis, check, (*files, item.target.path))
        outcome = await checks.recheck(self._extensions, self._root, copy, check, files)
        if outcome.state is not RunState.SUCCEEDED:
            return self._end(item, "failed", f"Проверка копии не удалась: {outcome.reason}")
        problem = checks.verdict(item.target, before, outcome.report.findings)
        if problem:
            return self._end(item, "failed", problem)
        item = msgspec.structs.replace(item, verified=True)
        if len(files) > 1 or any(changes[path] is None for path in files):
            return self._end(item, "review", "Изменено несколько файлов — нужно решение")
        return await self.apply(item)

    async def apply(self, item: FixItem) -> FixItem:
        """Write the saved change into the project, if its files did not move on."""
        patch = self._history.text(item.fix_id, "patch")
        if not patch:
            return self._end(item, "failed", "Изменение не сохранилось")
        item = self._step(item, "apply", "Применяю к проекту")
        problem = await asyncio.to_thread(apply_patch, self._root, patch.encode())
        if problem:
            return self._end(item, "failed", problem)
        _ = self._analysis.indexer.refresh(full=False)
        return self._end(item, "applied", "Исправлено и проверено")

    def _step(self, item: FixItem, stage: str, step: str) -> FixItem:
        now = now_ms()
        item = msgspec.structs.replace(
            item, state="running", stage=stage, step=step, stage_at_ms=now,
            started_at_ms=item.started_at_ms or now, stages=_spent(item, now))
        self._show(item)
        return item

    def _end(self, item: FixItem, state: str, reason: str) -> FixItem:
        now = now_ms()
        item = msgspec.structs.replace(
            item, state=state, step="", reason=reason, finished_at_ms=now, stage_at_ms=0,
            stages=_spent(item, now), activity=tuple(self.activity))
        self._show(item)
        return item

    def _seen(self, line: str) -> None:
        self.activity.append(f"{time.strftime('%H:%M:%S')} {line}")
        self._show(None)

def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _spent(item: FixItem, now: int) -> dict[str, int]:
    """The time per stage, with the present stage counted up to ``now``."""
    stages = dict(item.stages)
    if item.stage and item.stage_at_ms:
        stages[item.stage] = stages.get(item.stage, 0) + now - item.stage_at_ms
    return stages
