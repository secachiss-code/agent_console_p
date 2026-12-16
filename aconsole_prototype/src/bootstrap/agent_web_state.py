"""What an agent sees of one question of its web dialog, and how ``web_wait`` waits for it."""

from __future__ import annotations

import asyncio

from application.use_cases.web_delivery_rules import ACTIONS, FINAL, cli_state, needs_person
from bootstrap.browser_errors import invalid
from contracts import web_tool_dto as tool
from contracts.web_dto import WebTaskView
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources

_POLL_S = 1.0


def dialog_state(
    resources: ProjectResources, task: WebTaskView, question_id: str = "", note: str = "",
) -> tool.WebDialogState:
    """The state of ``question_id``, or of the last question of the dialog."""
    with resources.reads.connection() as connection:
        found = (questions.find(connection, task.task_id, question_id) if question_id
                 else questions.last(connection, task.task_id))
        answer = store.message_text(connection, task.task_id, found.answer_id) \
            if found is not None and found.answer_id else ""
    if found is None:
        return tool.WebDialogState(dialog=task.task_id, site=task.provider_id, title=task.title,
                                   state="answered", note=note)
    return tool.WebDialogState(
        dialog=task.task_id, site=task.provider_id, title=task.title,
        state=cli_state(found.state, found.reason), answer=answer,
        note=note or ACTIONS.get(found.state, ""), question=found.question_id,
        delivery_state=found.state, reason=found.reason)


async def wait(
    resources: ProjectResources, task: WebTaskView, question_id: str, seconds: int,
) -> tool.WebDialogState:
    """Wait for one question fixed at the start of the call."""
    with resources.reads.connection() as connection:
        fixed = (questions.find(connection, task.task_id, question_id) if question_id
                 else questions.last(connection, task.task_id))
    if fixed is None:
        raise invalid("No such question in this dialog: read web_dialogs.")
    deadline = asyncio.get_running_loop().time() + seconds
    while True:
        with resources.reads.connection() as connection:
            found = store.find_task(connection, task.task_id)
            current = questions.find(connection, task.task_id, fixed.question_id)
        if found is None or current is None:
            raise invalid("The dialog was deleted.")
        if current.state in FINAL or current.state == "approval" and current.reason \
                or needs_person(current.state) \
                or asyncio.get_running_loop().time() >= deadline:
            return dialog_state(resources, found, fixed.question_id)
        await asyncio.sleep(_POLL_S)
