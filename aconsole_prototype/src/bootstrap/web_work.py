"""The work of web models in dialogs of a person: tools of their answers, then the next turn.

Concepts have rules of their own in ``concept_answers``; nothing here touches them.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.token_estimate import estimate_tokens
from application.use_cases.web_question_dto import NewQuestion, WebQuestion
from application.use_cases.web_tool_text import RESULTS, calls_in
from application.use_cases.web_work_dto import Call, Work
from bootstrap.browser_projects import BrowserProjects
from bootstrap.web_compose import Compose, composer, ours
from bootstrap.web_tools import WebTools
from contracts.web_dto import WebSkill
from contracts.web_work_dto import WebFileView
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as tasks
from infrastructure.persistence import web_work_store as store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.web.web_catalog import WebAccountCatalog
from infrastructure.web.web_skills import all_skills

MAX_STEPS = 6
"""Turns of tools in a row; after them the results wait for a question of the person."""


@final
class WebWork:
    def __init__(
        self, projects: BrowserProjects, catalog: WebAccountCatalog, skills: Path | None,
    ) -> None:
        self._projects = projects
        self._catalog = catalog
        self.folder = skills
        self._lock = asyncio.Lock()

    @property
    def sites(self) -> dict[str, str]:
        return {item.id: item.title for item in self._catalog.providers.values()}

    def skills(self, principal: Principal) -> dict[str, WebSkill]:
        """Read again every time: a person may edit the files at any moment."""
        root = self._projects.entry(principal).root
        return all_skills(self._catalog.skills, self.folder, root)

    async def compose(self, principal: Principal) -> Compose:
        return composer(await asyncio.to_thread(self.skills, principal), self.sites)

    async def recover(self, principal: Principal) -> bool:
        """Run the tools of every answer that still waits for them; whether there was one."""
        entry = self._projects.entry(principal)
        resources = await entry.workspace.projects.activate(entry.workspace.project_id, principal)
        async with self._lock:
            with resources.reads.connection() as connection:
                found = store.open_work(connection)
            if not found:
                return False
            skills = await asyncio.to_thread(self.skills, principal)
            for item in found:
                tools = WebTools(resources, entry.root,
                                 entry.workspace.services.analysis(resources).read, skills,
                                 self.sites, item.task_id)
                await _work(resources, tools, item)
        return True


async def _work(resources: ProjectResources, tools: WebTools, item: Work) -> None:
    calls: list[Call] = []
    kept: list[tuple[WebFileView, bytes]] = []
    for tool, args in calls_in(item.text):
        state, found = await tools.run(tool, args)
        file_id = ""
        if found.data:
            file_id = IdGenerator.web_task_id()
            kept.append((WebFileView(file_id=file_id, name=found.name, mime=found.mime,
                                     size=len(found.data)), found.data))
        calls.append(Call(tool, json.dumps(args, ensure_ascii=False), state, found.text,
                                file_id))

    def write(connection: sqlite3.Connection) -> None:
        task = tasks.find_task(connection, item.task_id)
        if task is None or not store.finish(connection, item, calls):
            return
        for file, data in kept:
            files.add(connection, task.session_id, file, data)
        # A closed dialog keeps its results for the next site of the conversation.
        if calls and not task.closed and task.auto_steps < MAX_STEPS \
                and not questions.open_turn(connection, item.task_id, "tool_results"):
            _ = questions.create(connection, task, NewQuestion(
                question_id=IdGenerator.web_task_id(), text=RESULTS, prompt="",
                turn="tool_results", state="queued", approval="person"))

    await resources.writer.submit(write)


def note_answer(connection: sqlite3.Connection, question: WebQuestion, message_id: str) -> None:
    """Runs in the transaction that saves an answer."""
    task = tasks.find_task(connection, question.task_id)
    if task is None:
        return
    text = tasks.message_text(connection, task.task_id, message_id)
    work = ours(task) and store.options(connection, task.session_id).tools and bool(calls_in(text))
    store.note_answer(connection, question, estimate_tokens(text), work)
