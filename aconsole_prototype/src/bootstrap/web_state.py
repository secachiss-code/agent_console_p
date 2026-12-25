"""Everything the Web panel shows, read after every command."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

from msgspec import structs

from bootstrap.web_dialog import providers
from contracts import web_dto as dto
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence import web_thread_store as threads
from infrastructure.persistence import web_work_store as work_store
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.web_check_store import load_checks
from infrastructure.persistence.web_settings_store import load_web_settings
from infrastructure.web.web_catalog import WebAccountCatalog


def web_state(
    resources: ProjectResources, skills: Mapping[str, dto.WebSkill], skills_folder: str,
    catalog: WebAccountCatalog,
    shared: ProjectRegistryQuery, obstacle: str, selected: str | None,
    companion: dto.WebCompanion | None, receipt: str,
) -> dto.WebState:
    settings = load_web_settings(shared)
    chosen = selected or ""
    with resources.reads.connection() as connection:
        tasks = store.list_tasks(connection)
        own = store.list_messages(connection, chosen)
        messages = tuple(_with_files(connection, chosen, item) for item in own)
        elsewhere = tuple(_with_files(connection, task_id, item)
                          for task_id, item in threads.elsewhere(connection, chosen))
        asked = questions.views(connection, chosen)
        calls = work_store.call_views(connection, chosen)
        task = next((item for item in tasks if item.task_id == chosen), None)
        options = work_store.options(connection, task.session_id) if task else None
    return dto.WebState(
        providers=providers(catalog, load_checks(shared), settings),
        skills=tuple(dto.WebSkillView(
            id=item.id, title=item.title, description=item.description, version=item.version,
            origin=item.origin) for item in skills.values()),
        tasks=tasks, obstacle=obstacle, selected=selected, messages=messages, earlier=elsewhere,
        agents=settings.agents, companion=companion, questions=asked, receipt=receipt,
        calls=calls, options=options, skills_folder=skills_folder)


def _with_files(
    connection: sqlite3.Connection, task_id: str, message: dto.WebMessageView,
) -> dto.WebMessageView:
    if message.role != "question":
        return structs.replace(message, files=files.received(
            connection, task_id, message.question_id))
    return structs.replace(message, files=files.attached(
        connection, task_id, message.message_id, own=True))
