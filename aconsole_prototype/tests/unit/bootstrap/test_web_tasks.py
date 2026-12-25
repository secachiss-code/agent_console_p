"""A task for a browser account, from the text to the saved answer, on a real project."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.web_rig import claim, event, head, web_rpc
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_handoff import HISTORY_CHARS, Turn, handoff
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_web_rpc import WebRpc
from contracts import web_dto as dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.project_state_location import project_state_path
from infrastructure.web.companion_folder import CompanionFolder

pytestmark = pytest.mark.thread_unsafe


@final
class _Browser:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def obstacle(self) -> str:
        return ""

    async def open(self, url: str) -> None:
        self.opened.append(url)


def _ask(text: str = "Выбрать базу", task: str | None = None, **other: str) -> dto.WebAskParams:
    return dto.WebAskParams(
        task_id=task, text=text, provider_id=other.get("provider", "kimi"),
        mode_id=other.get("mode", "chat"), skill_id=other.get("skill", "tech-overview"))


def test_conversation_goes_on_and_a_chosen_answer_becomes_a_concept(tmp_path: Path) -> None:
    async def scenario() -> str:
        async with WorkspaceRig(tmp_path) as rig:
            config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
            projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                                       lambda _project, _root, _epoch: rig.space)
            entry = await projects.open(rig.root)
            who = Principal(rig.project, "local", epoch=entry.epoch)
            browser = _Browser()
            web = WebRpc(projects, rig.settings, browser, lambda: "http://127.0.0.1:1",
                         CompanionFolder(None))

            state = await web.ask(who, _ask())
            ident = state.selected
            assert ident is not None and state.tasks[0].head_state == "queued"
            assert state.tasks[0].prompt.startswith("# Обзор технологии")
            assert state.tasks[0].prompt.endswith("Выбрать базу")
            # Opening the site says nothing about sending.
            noted = await web.open(who, dto.WebOpenParams(task_id=ident))
            assert noted.tasks[0].head_state == "queued"
            assert browser.opened == ["https://www.kimi.com/"]
            job = await claim(web, who)
            # Kimi is not allowed to send by itself: the person sends, the extension sees it.
            assert job is not None and job.task_id == ident and not job.send
            assert not (await event(web, who, job, "begin_send")).granted
            assert (await event(web, who, job, "needs_user")).state == "needs_user"
            assert (await event(web, who, job, "sent")).state == "sent"

            with pytest.raises(AconsoleError, match="сайт этой платформы"):
                _ = await web.queue.import_answer(who, dto.WebImportParams(
                    task_id=ident, text="Ответ", session_url="https://evil.dev/"))
            state = await web.queue.import_answer(who, dto.WebImportParams(
                task_id=ident, question_id=job.question_id, attempt_id=job.attempt_id,
                text="# Вывод\n\nБрать [SQLite](https://sqlite.org/).", reply_id="reply-1",
                session_url="https://www.kimi.com/chat/7",
                sources=(dto.WebSource(url="https://duckdb.org/", title="DuckDB"),)))
            assert state.tasks[0].state == "imported" and len(state.messages) == 2
            first = state.messages[1].message_id

            state = await web.ask(who, _ask("А нагрузка?", ident))
            assert state.tasks[0].prompt == "А нагрузка?" and len(state.tasks) == 1
            _ = await web.open(who, dto.WebOpenParams(task_id=ident))
            assert browser.opened[-1] == "https://www.kimi.com/chat/7"
            state = await web.queue.import_answer(who, dto.WebImportParams(
                task_id=ident, text="Иначе"))
            assert [role for role, _ in _talk(state)] == ["question", "answer"] * 2
            assert state.tasks[0].session_url == "https://www.kimi.com/chat/7"
            assert _talk(await web.read(who, dto.WebTaskParams(task_id=ident))) == _talk(state)

            # Nothing becomes a concept until a person says so.
            session = await _session(rig)
            assert (await rig.panel(session, "concepts", ident))["data"] is None
            for message in (first, first, state.messages[3].message_id):
                _ = await web.keep(who, dto.WebKeepParams(task_id=ident, message_id=message))
            shown = str((await rig.panel(session, "concepts", ident))["data"])
            assert "Иначе" in shown and "Выбрать базу · Kimi" in shown
            with pytest.raises(AconsoleError, match="уже нет"):
                _ = await web.keep(who, dto.WebKeepParams(task_id=ident, message_id="question"))

            marked = await web.verify(who, dto.WebVerifyParams(
                provider_id="kimi", mode_id="deep-research", available=False))
            kimi = next(item for item in marked.providers if item.id == "kimi")
            assert [mode.available for mode in kimi.modes] == [None, False]

            _ = await web.open(who, dto.WebOpenParams())
            assert browser.opened[-1] == "http://127.0.0.1:1"
            assert (await web.delete(who, dto.WebTaskParams(task_id=ident))).tasks == ()
            with pytest.raises(AconsoleError, match="удалён"):
                _ = await web.open(who, dto.WebOpenParams(task_id=ident))
            return rig.project

    project = asyncio.run(scenario())
    path = project_state_path(tmp_path / "data" / "projects", project)
    with closing(sqlite3.connect(path)) as connection:
        rows: list[tuple[object, ...]] = connection.execute(
            """SELECT c.revision_num, r.provider_id, r.mode_id, r.skill_id, r.session_url,
            json_array_length(c.sources_json)
            FROM web_results r JOIN concept_revisions c USING (revision_id)
            ORDER BY c.revision_num""").fetchall()
    assert rows == [
        (1, "kimi", "chat", "tech-overview", "https://www.kimi.com/chat/7", 2),
        (2, "kimi", "chat", "tech-overview", "https://www.kimi.com/chat/7", 0)]


def test_wrong_tasks_are_refused(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
            projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                                       lambda _project, _root, _epoch: rig.space)
            entry = await projects.open(rig.root)
            who = Principal(rig.project, "local", epoch=entry.epoch)
            web = WebRpc(projects, rig.settings, _Browser(), lambda: "",
                         CompanionFolder(None))
            for wrong in (_ask("  "), _ask(provider="nobody"), _ask(mode="agent"),
                          _ask(skill="nothing"), _ask(task="web_gone")):
                with pytest.raises(AconsoleError):
                    _ = await web.ask(who, wrong)
            assert (await web.list(who, None)).tasks == ()

    asyncio.run(scenario())


def test_a_conversation_moves_to_other_sites_with_everything_said(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            web, who = await web_rpc(rig, tmp_path)
            state = await web.ask(who, _ask("Что такое NATS?", provider="perplexity",
                                            mode="search", skill=""))
            first = state.selected
            assert first is not None
            _ = await web.queue.import_answer(who, dto.WebImportParams(
                task_id=first, text="Брокер, см. [сайт](https://nats.io/)."))
            state = await web.ask(who, dto.WebAskParams(
                text="А минусы?", provider_id="gemini", mode_id="chat", continues=first))
            second = state.selected
            assert second is not None and second != first
            job = await claim(web, who)
            assert job is not None and job.provider_id == "gemini" and not job.resumed
            order = ["Perplexity", "Что такое NATS?", "Брокер, см. сайт (https://nats.io/).",
                     "А минусы?"]
            places = [job.prompt.index(part) for part in order]
            assert places == sorted(places) and job.prompt.endswith("А минусы?")
            assert (await event(web, who, job, "needs_user")).state == "needs_user"
            # The panel keeps the question of the person, not the text made for the site.
            assert _talk(state) == [("question", "А минусы?")]
            assert [item.provider_id for item in state.earlier] == ["perplexity"] * 2
            _ = await web.queue.import_answer(who, dto.WebImportParams(
                task_id=second, text="Нет хранения.", session_url="https://gemini.google.com/app/1"))
            # Said on the first site meanwhile: the second one is told what it has missed.
            await asyncio.sleep(0.01)
            _ = await web.ask(who, _ask("Позже?", first))
            _ = await web.queue.import_answer(who, dto.WebImportParams(task_id=first, text="Да."))
            state = await web.ask(who, _ask("Точно?", second))
            prompt = head(state, second).prompt
            assert "ты пропустил" in prompt and "Позже?" in prompt and prompt.endswith("Точно?")
            assert "Нет хранения." not in prompt and "Что такое NATS?" not in prompt
            state = await web.ask(who, dto.WebAskParams(
                text="Итог?", provider_id="kimi", mode_id="chat", continues=second))
            assert state.selected is not None and len(state.tasks) == 3
            prompt = head(state, state.selected).prompt
            assert "Ответ модели Gemini:\nНет хранения." in prompt and "Позже?" in prompt
            # The question without an answer is not told as something that was discussed.
            assert "Точно?" not in prompt
            with pytest.raises(AconsoleError, match="удалён"):
                _ = await web.ask(who, dto.WebAskParams(
                    text="Ещё", provider_id="kimi", mode_id="chat", continues="web_gone"))

    asyncio.run(scenario())


def test_a_long_conversation_keeps_its_end_and_the_question() -> None:
    turns = [Turn(role, f"q{number}", "Kimi", f"{role} {number} " + "я" * 3000)
             for number in range(20) for role in ("question", "answer")]
    text = handoff(turns, "Дальше?")
    assert len(text) < HISTORY_CHARS + 1000 and text.endswith("Дальше?")
    assert "answer 19 " in text and "не вошли" in text
    # The goal is told in any case, the rest of the beginning is left out.
    assert "question 0 " in text and "answer 0 " not in text and "КОРОТКО О БОЛЕЕ РАННЕМ" in text
    huge = handoff([Turn("question", "q", "Kimi", "Начало"),
                    Turn("answer", "q", "Kimi", "а" * 90_000 + "конец")], "Дальше?")
    assert "Начало" in huge and "сокращена" in huge and "конец" in huge
    assert handoff([Turn("question", "q", "Kimi", "Без ответа")], "Дальше?") == "Дальше?"


def _talk(state: dto.WebState) -> list[tuple[str, str]]:
    return [(item.role, item.text) for item in state.messages]


async def _session(rig: WorkspaceRig) -> str:
    _ = rig.profile("codex", "")
    return await rig.session("Web", "codex")
