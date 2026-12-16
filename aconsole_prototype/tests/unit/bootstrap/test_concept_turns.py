"""Dialogs, revisions and turns of the Concepts tab (C01–C03, C08–C10)."""

from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

import pytest
from tests.unit.bootstrap.concept_rig import ConceptRig, block
from tests.unit.bootstrap.web_rig import claim, event
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.concept_body import ConceptBody
from application.use_cases.concept_tool_text import RESULTS
from contracts import concept_dto as dto
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence.concept_revision_ops import append_revision

pytestmark = pytest.mark.thread_unsafe


def test_a_new_dialog_stays_chosen_and_editors_do_not_overwrite(tmp_path: Path) -> None:
    """C01, C02, C03."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            slug = await work.create("Кэш", "Начало.")
            dialog = (await work.ask(slug, "Вопрос")).dialog
            fresh = await work.concepts.read(work.who, dto.ConceptReadParams(
                slug=slug, new_dialog=True))
            assert fresh.dialog is None and fresh.new_dialog and fresh.messages == ()
            assert (await work.read(slug)).dialog == dialog
            with pytest.raises(AconsoleError):
                _ = await work.concepts.read(work.who, dto.ConceptReadParams(
                    slug=slug, dialog=str(dialog), new_dialog=True))
            other = await work.ask(slug, "Другая беседа")
            assert other.dialog != dialog and len(other.dialogs) == 2

            # Sources of a revision stay with the edits made on top of it.
            resources = await work.resources()
            _ = await resources.writer.submit(lambda connection: append_revision(
                connection, rig.project, slug, 1, ConceptBody(
                    title="Кэш", summary="s", markdown_content="С источником.",
                    sources=({"url": "https://sqlite.org/", "title": "SQLite"},),
                    research_mode="manual", author_role="human", status="draft"), 1))
            first = await work.concepts.doc.save(work.who, dto.ConceptSaveParams(
                slug=slug, revision=2, title="Кэш", markdown="Первый редактор."))
            assert first.current == 3 and [s.url for s in first.sources] == ["https://sqlite.org/"]
            with pytest.raises(AconsoleError) as error:
                _ = await work.concepts.doc.save(work.who, dto.ConceptSaveParams(
                    slug=slug, revision=2, title="Кэш", markdown="Второй редактор."))
            assert error.value.code is ErrorCode.CONCEPT_REVISION_CONFLICT
            assert (error.value.details.get("expected_revision"),
                    error.value.details.get("current_revision")) == (2, 3)

            renamed = await work.concepts.doc.save(work.who, dto.ConceptSaveParams(
                slug=slug, revision=3, title="Быстрый кэш", markdown="Переименовано."))
            assert renamed.title == "Быстрый кэш"
            old = await work.concepts.read(work.who, dto.ConceptReadParams(slug=slug, revision=3))
            assert (old.title, old.title_inferred, old.current) == ("Кэш", False, 4)
            _ = await resources.writer.submit(lambda connection: connection.execute(
                "UPDATE concept_revisions SET title = NULL WHERE revision_num = 1").close())
            legacy = await work.concepts.read(work.who, dto.ConceptReadParams(
                slug=slug, revision=1))
            assert (legacy.title, legacy.title_inferred) == ("Быстрый кэш", True)
            with pytest.raises(AconsoleError):
                _ = await work.concepts.doc.restore(work.who, dto.ConceptRestoreParams(
                    slug=slug, revision=3, head=3))
            restored = await work.concepts.doc.restore(work.who, dto.ConceptRestoreParams(
                slug=slug, revision=3, head=4))
            assert (restored.current, restored.title, restored.markdown) == (
                5, "Кэш", "Первый редактор.")
            assert [s.url for s in restored.sources] == ["https://sqlite.org/"]

    asyncio.run(scenario())


def test_the_201st_proposal_is_seen_and_blocks(tmp_path: Path) -> None:
    """C08."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            slug = await work.create("Кэш", "Текст.")
            dialog = (await work.ask(slug, "Начни")).dialog
            assert dialog is not None
            await work.answer(await work.take(), "Готово.", "r0")
            old = [calls.NewCall("concept_read", "{}", "done", "ok", "")] * 200
            resources = await work.resources()

            def history(connection: sqlite3.Connection) -> None:
                for index in range(4):
                    _ = calls.add_calls(connection, slug, dialog, f"old{index}", 1,
                                        old[:50])
                _ = calls.add_calls(connection, slug, dialog, "late", 1, [calls.NewCall(
                    "concept_write", '{"markdown": "Новое"}', "pending", "", "")])
                connection.execute("UPDATE web_tasks SET auto_steps = 0").close()

            await resources.writer.submit(history)
            _ = await work.ask(slug, "Дальше", dialog)
            state = await work.read(slug, dialog)
            waiting = [item for item in state.calls if item.state == "pending"]
            assert len(state.calls) == 201 and len(waiting) == 1
            assert state.blocked == "decisions"
            assert await claim(work.web, work.who) is None
            state = await work.decide(waiting[0].call_id, False)
            assert state.blocked == ""

    asyncio.run(scenario())


def test_after_six_automatic_turns_results_join_the_person(tmp_path: Path) -> None:
    """C09."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            slug = await work.create("Кэш", "Текст.")
            dialog = (await work.ask(slug, "Начни")).dialog
            assert dialog is not None
            for step in range(7):
                job = await work.take()
                await work.answer(job, block("concept_read"), f"r{step}")
            state = await work.read(slug, dialog)
            assert [m.text for m in state.messages if m.role == "question"].count(RESULTS) == 6
            # The seventh results wait for the person and no turn of results comes.
            assert await claim(work.web, work.who) is None
            _ = await work.ask(slug, "Что дальше?", dialog)
            job = await work.take()
            assert job.prompt.startswith(RESULTS) and job.prompt.endswith("Что дальше?")
            await work.answer(job, block("concept_read"), "r8")
            state = await work.read(slug, dialog)
            assert next(t for t in state.dialogs if t.task_id == dialog).auto_steps == 0
            job = await work.take()
            assert job.prompt.startswith(RESULTS)

    asyncio.run(scenario())


def test_a_withdrawn_file_permission_voids_the_prepared_text(tmp_path: Path) -> None:
    """C10."""
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            work = await ConceptRig.open(rig, tmp_path)
            _ = (rig.root / "secret.py").write_text("TOKEN = 1\n", encoding="utf-8")
            slug = await work.create("Кэш", "Текст.")
            _ = await work.concepts.configure(work.who, dto.ConceptConfigureParams(
                slug=slug, files=True))
            dialog = (await work.ask(slug, "Прочитай")).dialog
            assert dialog is not None
            await work.answer(await work.take(), block("file_read", path="secret.py"), "r1")
            prepared = await work.take()
            assert "TOKEN = 1" in prepared.prompt
            _ = await work.concepts.configure(work.who, dto.ConceptConfigureParams(
                slug=slug, files=False))
            assert not (await event(work.web, work.who, prepared, "begin_send")).granted
            again = await work.take()
            assert again.attempt_id != prepared.attempt_id
            assert "TOKEN = 1" not in again.prompt and "отозвал" in again.prompt

    asyncio.run(scenario())
