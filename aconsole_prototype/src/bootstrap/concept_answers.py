"""Work once on each saved answer of a web model: note its calls and run its reads.

A job is written with the answer. Reads run outside the writer; the calls and
the end of the job are written together, keyed by the answer and the place of
each call, so a repeat after a crash adds nothing and starts where it stopped.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Awaitable, Callable

from application.use_cases.concept_tool_text import READS, WRITES, calls_in
from application.use_cases.web_question_dto import WebQuestion
from bootstrap.concept_decisions import check
from bootstrap.concept_tools import ConceptPlace
from bootstrap.concept_turns import ORIGIN, go_on
from infrastructure.persistence import concept_call_store as calls
from infrastructure.persistence import concept_job_store as jobs
from infrastructure.persistence import web_task_store as store
from infrastructure.persistence.project_db_registry import ProjectResources

type Places = Callable[[str], Awaitable[ConceptPlace]]


def note_job(connection: sqlite3.Connection, question: WebQuestion, answer_id: str) -> None:
    """Runs in the transaction that saves an answer of a dialog of a concept."""
    task = store.find_task(connection, question.task_id)
    if task is None or not task.origin_session.startswith(ORIGIN):
        return
    jobs.add(connection, jobs.ConceptJob(task.task_id, answer_id,
                                         task.origin_session.removeprefix(ORIGIN),
                                         question.question_id, question.base_revision))


async def work(resources: ProjectResources, place_of: Places, task_id: str = "") -> int:
    """Finish the open jobs of one dialog, or of the project; the number finished."""
    with resources.reads.connection() as connection:
        found = jobs.open_jobs(connection, task_id)
    done = 0
    for job in found:
        with resources.reads.connection() as connection:
            text = store.message_text(connection, job.task_id, job.answer_id)
        place = await place_of(job.slug)
        noted: list[calls.NewCall] = []
        for tool, args in calls_in(text):
            encoded = json.dumps(args, ensure_ascii=False)
            if tool in READS:
                state, result, kind = await place.run(tool, args, job.base_revision)
                noted.append(calls.NewCall(tool, encoded, state, result, kind))
            elif tool in WRITES:
                error = check(tool, args)
                noted.append(calls.NewCall(tool, encoded, "failed" if error else "pending",
                                           error, ""))
            else:
                noted.append(calls.NewCall(tool, encoded, "failed",
                                           f"Нет такого инструмента: {tool}", ""))

        def write(connection: sqlite3.Connection, job: jobs.ConceptJob = job,
                  noted: list[calls.NewCall] = noted) -> bool:
            _ = calls.add_calls(connection, job.slug, job.task_id, job.answer_id,
                                job.base_revision, noted)
            finished = jobs.finish(connection, job)
            _ = go_on(connection, job.task_id)
            return finished

        done += await resources.writer.submit(write)
    return done
