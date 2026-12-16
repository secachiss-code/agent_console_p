"""The turns of a dialog in which a web model works on a concept.

The next question waits until the last answer is worked on and every change it
proposed is decided. Results then go back in a turn of their own, up to
``MAX_STEPS`` such turns in a row; after that they join the earliest question
of the person. The text of a question is made when it is claimed, so it holds
the current revision and only the results that may still be sent.
"""

from __future__ import annotations

import sqlite3

from application.use_cases.concept_outgoing import outgoing
from application.use_cases.concept_outgoing_dto import Context, Result
from application.use_cases.concept_tool_text import RESULTS
from application.use_cases.web_question_dto import NewQuestion, WebQuestion
from contracts.concept_dto import ConceptCallView
from contracts.web_dto import WebTaskView
from core.tools.id_generator import IdGenerator
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence import concept_job_store as jobs
from infrastructure.persistence import concept_work_store as concepts
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_task_store as store

MAX_STEPS = 6
ORIGIN = "concept:"


def blocked(connection: sqlite3.Connection, task_id: str) -> str:
    """Why the next question of a dialog waits: ``processing``, ``decisions`` or nothing."""
    if jobs.busy(connection, task_id):
        return "processing"
    return "decisions" if calls.pending(connection, task_id) else ""


def go_on(connection: sqlite3.Connection, task_id: str) -> bool:
    """After an answer or a decision: queue a turn of results when one is due."""
    task = store.find_task(connection, task_id)
    if task is None or task.closed or blocked(connection, task_id):
        return False
    if not calls.unsent(connection, task_id) or task.auto_steps >= MAX_STEPS:
        return False
    if questions.open_turn(connection, task_id, "tool_results"):
        return False
    _ = questions.create(connection, task, NewQuestion(
        question_id=IdGenerator.web_task_id(), text=RESULTS, prompt="", turn="tool_results",
        state="queued", approval="person"))
    return True


def compose(
    connection: sqlite3.Connection, task: WebTaskView, question: WebQuestion,
) -> tuple[str, str]:
    """The text for the site, ``("", "wait")``, or a reason to hold the question."""
    if blocked(connection, task.task_id):
        return "", "wait"
    slug = task.origin_session.removeprefix(ORIGIN)
    project = concepts.project_of(connection, slug)
    document = concepts.read_concept(connection, project, slug) if project else None
    if document is None:
        return "", "concept_deleted"
    bound = set(calls.bound_to(connection, task.task_id, question.question_id))
    results = list(calls.unsent(connection, task.task_id))
    results += [item for item in _bound(connection, task.task_id, bound)
                if item.call_id not in {found.call_id for found in results}]
    if question.turn == "tool_results" and not results:
        _ = questions.move(connection, question, "cancel", "nothing_to_send")
        return "", "wait"
    seen = questions.last_seen(connection, task.task_id, question.seq)
    text = "" if question.turn == "tool_results" else question.text
    prompt, reason = outgoing(Context(
        title=document.body.title, markdown=document.body.markdown_content,
        revision=document.revision_num, files=concepts.files_allowed(connection, slug),
        first=seen is None, changed=seen is not None and seen != document.revision_num),
        text, tuple(Result(item.tool, item.state, item.result, "file" if item.file else "")
                    for item in results))
    if reason:
        return "", reason
    calls.bind(connection, [item.call_id for item in results], question.question_id)
    questions.set_base(connection, question, document.revision_num)
    return prompt, ""


def _bound(connection: sqlite3.Connection, task_id: str, bound: set[str]) -> list[
        ConceptCallView]:
    found = (calls.find_call(connection, call_id) for call_id in sorted(bound))
    return [item for item in found if item is not None and item.task_id == task_id]

