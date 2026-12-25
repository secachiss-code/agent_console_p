"""Which dialog and which session a question of a person belongs to."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

from msgspec import structs

from application.use_cases.read_app_snapshot import Principal
from application.use_cases.web_question_dto import NewQuestion
from bootstrap.browser_errors import invalid
from bootstrap.browser_sessions import require_session
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.web_compose import MAX_FILES, Compose
from bootstrap.web_dialog import new_task, next_question
from bootstrap.web_queue_rpc import task_of
from contracts import web_dto as dto
from contracts.browser_command_dto import RenameSessionParams
from contracts.web_dto import WebSkill
from contracts.web_session import WEB_TITLE
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence import web_file_store as file_store
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as tasks
from infrastructure.persistence import web_work_store as work
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.web_thread_store import dialog_of
from infrastructure.web.web_catalog import WebAccountCatalog


def asked_task(
    catalog: WebAccountCatalog, skills: Mapping[str, WebSkill], resources: ProjectResources,
    raw: dto.WebAskParams, text: str,
) -> dto.WebTaskView:
    """The dialog of the question: named, of the chosen site in this conversation, or new."""
    known = raw.task_id
    if known is None and raw.continues:
        source = task_of(resources, raw.continues)
        with resources.reads.connection() as connection:
            known = dialog_of(connection, source.task_id, raw.provider_id, raw.mode_id)
    if known is not None:
        found = task_of(resources, known)
        _require_active(resources, found.session_id)
        return next_question(catalog, found, text)
    _require_active(resources, raw.session_id)
    skill = skills.get(raw.skill_id)
    if raw.skill_id and skill is None:
        raise invalid("Такого скилла нет.")
    made = new_task(catalog, raw.provider_id, raw.mode_id, "", text, continues=raw.continues,
                    session=raw.session_id)
    return structs.replace(made, skill_id=raw.skill_id,
                           skill_version=skill.version if skill else "")


async def ask_question(
    resources: ProjectResources, task: dto.WebTaskView, new: NewQuestion, files: tuple[str, ...],
    compose: Compose,
) -> str:
    """Queue the question with the text its site would get now; a claim makes it anew."""
    def write(connection: sqlite3.Connection) -> str:
        if len(files) > MAX_FILES or not file_store.known(connection, task.session_id, files):
            raise invalid(f"Добавьте файлы ещё раз, не больше {MAX_FILES}.")
        made = questions.create(connection, task, new)
        saved = questions.find(connection, task.task_id, made)
        found = tasks.find_task(connection, task.task_id)
        # A repeated request found the question it had made: nothing is added to it.
        if made != new.question_id or saved is None or found is None:
            return made
        file_store.attach(connection, task.task_id, made, files, own=True)
        if task.skill_id and task.session_id:
            options = work.options(connection, task.session_id)
            work.save_options(connection, task.session_id, structs.replace(
                options, skills=tuple(dict.fromkeys((*options.skills, task.skill_id)))))
        text, reason = compose(connection, found, saved)
        if reason == "payload_too_large":
            raise invalid("Вопрос вместе с перепиской и скиллами не помещается: сократите его.")
        if not text:
            questions.set_prompt(connection, saved, new.text)
        return made

    return await resources.writer.submit(write)


async def place_task(
    space: BrowserWorkspace, principal: Principal, resources: ProjectResources,
    task: dto.WebTaskView,
) -> None:
    """A page from before Web sessions names none: make one. A new session takes the
    title of its first question."""
    if not task.session_id:
        await space.sessions.adopt_web(resources, space.root)
        return
    title = "".join(char for char in task.title if char.isprintable()).strip()
    if title and require_session(resources, task.session_id).title == WEB_TITLE:
        _ = await space.sessions.rename(
            principal, RenameSessionParams(session_id=task.session_id, title=title))


def _require_active(resources: ProjectResources, session_id: str) -> None:
    if session_id and require_session(resources, session_id).status is not SessionStatus.ACTIVE:
        raise invalid("Сессия в архиве: восстановите её, чтобы продолжить диалог.")
