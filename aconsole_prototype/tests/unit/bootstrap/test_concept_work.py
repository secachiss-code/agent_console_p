"""A web model works on a concept: reads by itself, changes and a plan after a person."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.unit.bootstrap.concept_rig import ConceptRig, block
from tests.unit.bootstrap.web_rig import claim
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.concept_tool_text import RESULTS
from bootstrap import concept_decisions
from contracts import concept_dto as dto
from contracts import web_dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.workspace_panel_reads import plans

pytestmark = pytest.mark.thread_unsafe

_PLAN = {"title": "Кэш", "nodes": [{"key": "a", "title": "Слой", "paths": ["app.py"]},
                                   {"key": "b", "title": "Тесты", "after": ["a"]}]}


def _plans(rig: ConceptRig, resources: ProjectResources) -> int:
    with resources.reads.connection() as connection:
        made = plans(connection, rig.rig.project, None)
    choices = made["choices"]
    assert isinstance(choices, tuple)
    return len(choices)  # pyright: ignore[reportUnknownArgumentType]


def test_model_reads_proposes_and_a_person_applies(tmp_path: Path) -> None:
    """The whole loop, C04 (one plan, repeats after a restart) and C06 (a stale proposal)."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            _ = (rig.root / "app.py").write_text("print(1)\n", encoding="utf-8")
            slug = await work.create("Кэш", "## Цель\n\nБыстрее.")
            with pytest.raises(AconsoleError, match="автоматическую|автоматически"):
                _ = await work.concepts.ask(work.who, dto.ConceptAskParams(
                    slug=slug, text="Дополни", provider_id="perplexity"))
            state = await work.ask(slug, "Дополни риски")
            dialog = state.dialog
            assert dialog is not None and [m.text for m in state.messages] == ["Дополни риски"]
            job = await work.take()
            assert "```aconsole" in job.prompt and "Быстрее." in job.prompt

            await work.answer(job, block("concept_read") + "\n\n" + block(
                "concept_section", heading="Риски", markdown="Устаревание."), "r1")
            state = await work.read(slug, dialog)
            assert [(c.tool, c.state) for c in state.calls] == [
                ("concept_read", "done"), ("concept_section", "pending")]
            assert state.calls[0].result.startswith("Ревизия 1") and state.blocked == "decisions"
            assert state.calls[1].base_revision == 1
            assert await claim(work.web, work.who) is None

            pending = state.calls[1].call_id
            state = await work.decide(pending, True)
            assert state.current == 2 and state.markdown.endswith("## Риски\n\nУстаревание.\n")
            assert state.messages[-1].text == RESULTS
            repeated = await work.decide(pending, True)
            assert repeated.current == 2
            with pytest.raises(AconsoleError) as error:
                _ = await work.decide(pending, False)
            assert error.value.details.get("reason") == "decision_conflict"
            job = await work.take()
            assert job.prompt.startswith("Концепция изменилась, текущая ревизия 2")
            assert RESULTS in job.prompt and "Сохранена ревизия 2." in job.prompt

            # A proposal made for revision 2 after a person saved revision 3 is stale.
            await work.answer(job, block("concept_write", markdown="Всё заново."), "r2")
            stale = (await work.read(slug, dialog)).calls[-1]
            _ = await work.concepts.doc.save(work.who, dto.ConceptSaveParams(
                slug=slug, revision=2, title="Кэш", markdown="Правка человека."))
            state = await work.decide(stale.call_id, True)
            assert state.current == 3 and state.calls[-1].state == "conflict"
            assert state.markdown == "Правка человека."

            job = await work.take()
            await work.answer(job, block("file_read", path="app.py"), "r3")
            state = await work.read(slug, dialog)
            assert state.calls[-1].state == "failed" and "не разрешил" in state.calls[-1].result
            _ = await work.concepts.configure(work.who, dto.ConceptConfigureParams(
                slug=slug, files=True))
            job = await work.take()
            await work.answer(job, block("file_read", path="app.py") + "\n"
                              + block("plan_draft", **_PLAN), "r4")
            state = await work.read(slug, dialog)
            assert [c.state for c in state.calls[-2:]] == ["done", "pending"]
            assert "1: print(1)" in state.calls[-2].result and state.calls[-2].file
            plan_call = state.calls[-1].call_id
            first, second = await asyncio.gather(work.decide(plan_call, True),
                                                 work.decide(plan_call, True))
            assert first.calls[-1].result == second.calls[-1].result
            assert "Черновик плана" in first.calls[-1].result
            # After a restart the same decision returns the same plan.
            again = await ConceptRig(rig, work.web, work.who).decide(plan_call, True)
            assert again.calls[-1].result == first.calls[-1].result
            assert _plans(work, await work.resources()) == 1

            state = await work.ask(slug, "Спасибо", dialog)
            assert state.messages[-1].text == "Спасибо"
            state = await work.concepts.doc.delete(work.who, dto.ConceptRefParams(slug=slug))
            assert state.selected is None and (await work.web.list(work.who, None)).tasks == ()

    asyncio.run(scenario())


def test_a_bad_graph_or_a_failed_write_leaves_no_plan(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """C05."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            slug = await work.create("План", "Текст.")
            dialog = (await work.ask(slug, "Сделай план")).dialog
            assert dialog is not None
            cycle = {"nodes": [{"key": "a", "after": ["b"]}, {"key": "b", "after": ["a"]}]}
            unknown = {"nodes": [{"key": "a", "after": ["nobody"]}]}
            await work.answer(await work.take(), block("plan_draft", **cycle) + "\n"
                              + block("plan_draft", **unknown) + "\n"
                              + block("plan_draft", **_PLAN), "r1")
            state = await work.read(slug, dialog)
            assert [c.state for c in state.calls] == ["failed", "failed", "pending"]
            assert all(c.result for c in state.calls[:2])

            def broken(*_args: object, **_kwargs: object) -> object:
                raise sqlite3.OperationalError("disk I/O error")

            monkeypatch.setattr(concept_decisions, "save_draft_if_current", broken)
            with pytest.raises(sqlite3.OperationalError):
                _ = await work.decide(state.calls[2].call_id, True)
            assert _plans(work, await work.resources()) == 0
            assert (await work.read(slug, dialog)).calls[2].state == "pending"
            monkeypatch.undo()
            state = await work.decide(state.calls[2].call_id, True)
            assert state.calls[2].state == "applied"
            assert _plans(work, await work.resources()) == 1

    asyncio.run(scenario())


def test_an_answer_saved_before_a_crash_is_worked_on_once(tmp_path: Path) -> None:
    """C07."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            slug = await work.create("Кэш", "Текст.")
            dialog = (await work.ask(slug, "Посмотри")).dialog
            assert dialog is not None
            job = await work.take()
            # The daemon stops after the answer was saved, before working on it.
            work.web.queue.answered = None
            await work.answer(job, block("concept_read") + "\n" + block(
                "concept_section", heading="Итог", markdown="Да."), "r1")
            resources = await work.resources()
            with resources.reads.connection() as connection:
                waiting: object = connection.execute(  # pyright: ignore[reportAny]
                    "SELECT COUNT(*) FROM concept_jobs WHERE stage = 'new'").fetchone()
            assert waiting == (1,)
            restarted = ConceptRig(rig, work.web, work.who)
            _ = await asyncio.gather(restarted.concepts.recover(work.who),
                                 restarted.concepts.recover(work.who))
            state = await restarted.read(slug, dialog)
            assert [(c.tool, c.state) for c in state.calls] == [
                ("concept_read", "done"), ("concept_section", "pending")]
            imported = await work.web.queue.import_answer(work.who, web_dto.WebImportParams(
                task_id=job.task_id, question_id=job.question_id, attempt_id=job.attempt_id,
                text=block("concept_read") + "\n" + block(
                    "concept_section", heading="Итог", markdown="Да."), reply_id="r1"))
            assert imported.receipt == "r1"
            await restarted.concepts.recover(work.who)
            assert len((await restarted.read(slug, dialog)).calls) == 2

    asyncio.run(scenario())
