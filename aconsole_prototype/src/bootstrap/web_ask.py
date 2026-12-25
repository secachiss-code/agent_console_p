"""Which dialog and which session a question of a person belongs to."""

from __future__ import annotations

from application.use_cases.read_app_snapshot import Principal
from bootstrap.browser_errors import invalid
from bootstrap.browser_sessions import require_session
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.web_dialog import continued, new_task, next_question
from bootstrap.web_queue_rpc import task_of
from contracts import web_dto as dto
from contracts.browser_command_dto import RenameSessionParams
from contracts.web_session import WEB_TITLE
from domain.enums.domain_enums import SessionStatus
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.web.web_catalog import WebAccountCatalog


def asked_task(
    catalog: WebAccountCatalog, resources: ProjectResources, raw: dto.WebAskParams, text: str,
) -> dto.WebTaskView:
    """The dialog of the question, new or known, with the text to send."""
    if raw.task_id is not None:
        found = task_of(resources, raw.task_id)
        _require_active(resources, found.session_id)
        task = next_question(catalog, found, text)
    else:
        source = task_of(resources, raw.continues).task_id if raw.continues else ""
        _require_active(resources, raw.session_id)
        task = new_task(catalog, raw.provider_id, raw.mode_id, raw.skill_id, text,
                        continues=source, session=raw.session_id)
    with resources.reads.connection() as connection:
        return continued(catalog, connection, task, text)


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
