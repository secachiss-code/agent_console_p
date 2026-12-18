"""Make one attempt of a fix: check the finding, fix a private copy, check it, apply.

A safe fix of the analyzer costs no tokens and comes first when the method
allows it. A model works in its own new CLI session on a fresh copy of the
indexed files, with the project's caching policy and a prompt whose stable
start is shared by the batch. Only a copy in which the analyzer no longer
reports the finding, and reports no new error, may reach the project.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import final

import msgspec

from bootstrap import fix_checks as checks
from bootstrap.extension_services import ExtensionServices
from bootstrap.fix_agent_dto import Agent
from bootstrap.fix_apply import FixApply
from bootstrap.fix_launch import FixLaunches, usage_session
from bootstrap.fix_model_slots import FixModelSlots
from bootstrap.fix_prompt import build_prompt, module_section, project_section
from bootstrap.fix_steps import FixSteps
from bootstrap.fix_usage import FixUsage, collect
from bootstrap.project_analysis import ProjectAnalysis
from contracts.finding_fix_dto import FixItem
from domain.analysis.analysis_dto import EnabledCheck
from domain.analysis.analysis_enums import RunState
from domain.analysis.check_keys import matches
from infrastructure.agents.headless_fix import run_agent
from infrastructure.extensions.fix_workcopy import WorkCopy

_AGENT_S = 900.0


@final
class FixWorker:
    def __init__(
        self, root: Path, analysis: ProjectAnalysis, extensions: ExtensionServices,
        steps: FixSteps, apply: FixApply, launches: FixLaunches,
        usage: Callable[[], FixUsage | None], settled: Callable[[], Awaitable[None]],
        models: FixModelSlots | None = None,
    ) -> None:
        """``settled`` runs each time the checks caught up with the files; ``models`` hands
        out the agents that may work at once."""
        self._root = root
        self._analysis = analysis
        self._extensions = extensions
        self.steps = steps
        self.apply = apply
        self._launches = launches
        self._usage = usage
        self._settled = settled
        self._models = models or FixModelSlots(lambda: 1)

    async def run(self, item: FixItem, agent: Agent | None, slot: int = 0) -> FixItem:
        """``slot`` names the copy folder of the safe fix; the agent gets a slot of its own."""
        steps = self.steps
        steps.begin(item.attempt_id)
        item = steps.step(item, "check", "Жду свежую проверку")
        if not await checks.settle(self._analysis):
            return steps.end(item, "failed", "Проверки не закончились вовремя")
        await self._settled()
        target = item.target
        check = self._analysis.queue.checks.get((target.extension_id, target.check_id))
        if check is None:
            return steps.end(item, "failed", "Эта проверка выключена для проекта")
        found = await checks.current(self._analysis, target)
        if found is None:
            return steps.end(item, "skipped", "Замечания уже нет")
        line = found.finding.line
        if item.method in ("auto", "smart") and check.spec.fixes:
            item = await self._safe(item, check, slot)
            if item.state != "running":
                return item
        elif item.method == "auto":
            return steps.end(item, "failed", "Анализатор не исправляет сам; выберите агента")
        if agent is None:
            return steps.end(item, "failed", "Безопасного исправления нет; выберите CLI")
        if self._models.busy >= self._models.limit:
            item = steps.step(item, "wait", f"Ждёт свободного агента: заняты {self._models.busy}")
        async with self._models.slot(item.profile_id) as agent_slot:
            return await self._model(item, check, agent, line, agent_slot)

    async def _safe(self, item: FixItem, check: EnabledCheck, slot: int) -> FixItem:
        """The ended item, or the running one when a model should try."""
        item = self.steps.step(msgspec.structs.replace(item, tried=(*item.tried, "safe")), "safe")
        inputs = [path for path in self._analysis.queue.files
                  if matches(path, check.spec.inputs)]
        copy = await asyncio.to_thread(WorkCopy, self._root, [item.target.path, *inputs],
                                       self._folder(item, f"a{slot}"))
        try:
            outcome = await checks.safe_fix(self._extensions, self._root, copy, check,
                                            item.target.rule, item.target.path)
            if outcome.state is not RunState.SUCCEEDED:
                return self.steps.end(item, "failed",
                                      outcome.reason or "Автоисправление не удалось")
            if not outcome.edits:
                if item.method != "smart":
                    return self.steps.end(item, "failed", "У правила нет безопасного исправления")
                self.steps.note(item, "Автоисправление неприменимо: нет безопасной правки")
                return item
            copy.write(outcome.edits)
            return await self.apply.finish(item, check, copy, "", by_model=False)
        finally:
            await asyncio.to_thread(copy.close)

    async def _model(self, item: FixItem, check: EnabledCheck, agent: Agent, line: int,
                     slot: int) -> FixItem:
        steps = self.steps
        item = steps.step(msgspec.structs.replace(item, tried=(*item.tried, "model")), "copy")
        files = list(self._analysis.queue.files)
        copy = await asyncio.to_thread(WorkCopy, self._root, files, self._folder(item, f"m{slot}"))
        launch, policy, token = await self._launches.prepare(
            item.batch_id, item.profile_id, agent.executable, item.model)
        try:
            details = await self._analysis.file(None, item.target.path)
            hits, misses = self._launches.hits, self._launches.misses
            digest = details.record.digest if details.record else ""
            project = self._launches.cached(item.batch_id, f"project:{len(files)}:{_top(files)}",
                                            lambda: project_section(files))
            module = self._launches.cached(
                item.batch_id, f"module:{item.target.path}:{digest}",
                lambda: module_section(item.target.path, details.links, details.symbols))
            prompt = build_prompt(item.target, copy.folder, line, details.symbols, project, module)
            item = msgspec.structs.replace(item, prompt=prompt.info(
                policy, self._launches.hits - hits, self._launches.misses - misses))
            steps.note(item, policy)
            item = steps.step(item, "model", f"Работает {agent.kind}"
                              + (f" · {item.model}" if item.model else " · модель CLI"))
            attempt = item.attempt_id
            answer = await run_agent(
                agent.kind, agent.executable, item.model, prompt.text, copy.folder, _AGENT_S,
                lambda said: steps.seen(attempt, said),
                lambda kind, text: steps.output(attempt, kind, text), launch)
            item = msgspec.structs.replace(
                item, tokens_in=answer.tokens_in, tokens_out=answer.tokens_out,
                tokens_cached=answer.tokens_cached, tokens_write=answer.tokens_write,
                cost_usd=answer.cost_usd, provider_session=answer.session,
                model_reported=answer.model, exit_code=answer.exit_code, usage="cli")
            item = await self._collect(item, agent, copy.folder)
            self.apply.keep_answer(item, answer.text)
            if not answer.ok:
                return steps.end(item, "failed", answer.text or "Агент завершился с ошибкой")
            return await self.apply.finish(item, check, copy, answer.text, by_model=True)
        finally:
            self._launches.ended(item.batch_id, token)
            await asyncio.to_thread(copy.close)

    async def _collect(self, item: FixItem, agent: Agent, folder: Path) -> FixItem:
        """The provider's own log of the run, when AConsole can read it."""
        usage = self._usage()
        if usage is None or not item.provider_session:
            return item
        try:
            if await collect(usage.collector, agent.kind, agent.executable, folder,
                             item.provider_session, usage_session(item.batch_id)):
                read = await usage.totals(item.provider_session)
                if read.events:
                    # The provider's numbers replace the CLI's: never both in one sum.
                    return msgspec.structs.replace(
                        item, usage="canonical", tokens_in=read.fresh_in,
                        tokens_cached=read.cache_read, tokens_write=read.cache_write,
                        tokens_out=read.output, cost_usd=read.cost_usd or item.cost_usd)
        except Exception as error:  # noqa: BLE001 - a missing log never fails the fix
            self.steps.note(item, f"Журнал провайдера не прочитан: {error}")
        return item

    @staticmethod
    def _folder(item: FixItem, slot: str) -> Path:
        """One stable copy folder per slot of a batch; each attempt empties it first."""
        return Path(tempfile.gettempdir()) / f"aconsole-fix-{item.batch_id or item.fix_id}-{slot}"


def _top(files: list[str]) -> str:
    return ",".join(sorted({path.split("/")[0] for path in files if "/" in path}))[:400]
