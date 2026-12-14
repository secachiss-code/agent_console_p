"""A task for a browser account, from the text to the saved answer, on a real project."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import final

import pytest
from tests.unit.bootstrap.workspace_rig import WorkspaceRig

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import BrowserAccess
from bootstrap.browser_projects import BrowserProjects
from bootstrap.browser_web_rpc import WebRpc
from contracts import web_dto as dto
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.project_state_location import project_state_path

pytestmark = pytest.mark.thread_unsafe


@final
class _Browser:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def obstacle(self) -> str:
        return ""

    async def open(self, url: str) -> None:
        self.opened.append(url)


def _save(task: str | None = None, goal: str = "Выбрать базу", **other: str) -> dto.WebSaveParams:
    return dto.WebSaveParams(
        task_id=task, goal=goal, title=other.get("title", ""),
        provider_id=other.get("provider", "kimi"), mode_id=other.get("mode", "chat"),
        skill_id=other.get("skill", "tech-overview"))


def test_task_goes_to_the_site_and_its_answer_becomes_a_draft_concept(tmp_path: Path) -> None:
    async def scenario() -> str:
        async with WorkspaceRig(tmp_path) as rig:
            config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
            projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                                       lambda _project, _root, _epoch: rig.space)
            entry = await projects.open(rig.root)
            who = Principal(rig.project, "local", epoch=entry.epoch)
            browser = _Browser()
            web = WebRpc(projects, rig.settings, browser, lambda: "http://127.0.0.1:1")

            saved = await web.save(who, _save())
            ident = saved.selected
            assert ident is not None and saved.tasks[0].state == "draft"
            assert saved.tasks[0].title == "Выбрать базу"
            assert saved.tasks[0].prompt.endswith("Выбрать базу")
            sent = await web.open(who, dto.WebOpenParams(task_id=ident))
            assert sent.tasks[0].state == "sent" and browser.opened == ["https://www.kimi.com/"]

            with pytest.raises(AconsoleError, match="сайт этой платформы"):
                _ = await web.import_answer(who, dto.WebImportParams(
                    task_id=ident, text="Ответ", session_url="https://evil.dev/"))
            answer = dto.WebImportParams(
                task_id=ident, text="# Вывод\n\nБрать [SQLite](https://sqlite.org/).\n",
                session_url="https://www.kimi.com/chat/7",
                sources=(dto.WebSource(url="https://duckdb.org/", title="DuckDB"),))
            for _ in range(2):
                done = await web.import_answer(who, answer)
                assert (done.tasks[0].state, done.tasks[0].revision) == ("imported", 1)
            _ = await web.open(who, dto.WebOpenParams(task_id=ident))
            assert browser.opened[-1] == "https://www.kimi.com/chat/7"
            more = await web.import_answer(who, dto.WebImportParams(task_id=ident, text="Иначе"))
            assert more.tasks[0].revision == 2

            session = await _session(rig)
            shown = await rig.panel(session, "concepts", ident)
            assert "Иначе" in str(shown["data"]) and "draft" in str(shown["data"])

            marked = await web.verify(who, dto.WebVerifyParams(
                provider_id="kimi", mode_id="deep-research", available=False))
            kimi = next(item for item in marked.providers if item.id == "kimi")
            assert [mode.available for mode in kimi.modes] == [None, False]

            _ = await web.open(who, dto.WebOpenParams())
            assert browser.opened[-1] == "http://127.0.0.1:1"
            assert (await web.delete(who, dto.WebTaskParams(task_id=ident))).tasks == ()
            with pytest.raises(AconsoleError, match="удалена"):
                _ = await web.open(who, dto.WebOpenParams(task_id=ident))
            return rig.project

    project = asyncio.run(scenario())
    path = project_state_path(tmp_path / "data" / "projects", project)
    with closing(sqlite3.connect(path)) as connection:
        rows: list[tuple[object, ...]] = connection.execute(
            """SELECT c.revision_num, r.provider_id, r.mode_id, r.skill_id, r.session_url,
            json_array_length(c.sources_json), c.prompt_used LIKE '%Выбрать базу'
            FROM web_results r JOIN concept_revisions c USING (revision_id)
            ORDER BY c.revision_num""").fetchall()
    assert rows == [
        (1, "kimi", "chat", "tech-overview", "https://www.kimi.com/chat/7", 2, 1),
        (2, "kimi", "chat", "tech-overview", "", 0, 1)]


def test_wrong_tasks_are_refused(tmp_path: Path) -> None:
    async def scenario() -> None:
        async with WorkspaceRig(tmp_path) as rig:
            config = AppConfig(settings_path=tmp_path / "data" / "settings.db")
            projects = BrowserProjects(config, rig.settings, BrowserAccess("local"),
                                       lambda _project, _root, _epoch: rig.space)
            entry = await projects.open(rig.root)
            who = Principal(rig.project, "local", epoch=entry.epoch)
            web = WebRpc(projects, rig.settings, _Browser(), lambda: "")
            for wrong in (_save(goal="  "), _save(provider="nobody"), _save(mode="agent"),
                          _save(skill="nothing"), _save(task="web_gone")):
                with pytest.raises(AconsoleError):
                    _ = await web.save(who, wrong)
            assert (await web.list(who, None)).tasks == ()

    asyncio.run(scenario())


async def _session(rig: WorkspaceRig) -> str:
    _ = rig.profile("codex", "")
    return await rig.session("Web", "codex")
