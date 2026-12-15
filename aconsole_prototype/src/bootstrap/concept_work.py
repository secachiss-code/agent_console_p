"""The loop of a web model working on a concept.

An answer of the model may hold tool calls. Reads run at once; changes wait for
a person. When nothing waits, the results go back to the model as the next
question of the dialog, at most ``MAX_STEPS`` times in a row without a person.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import final

from msgspec import structs

from application.use_cases.concept_tool_text import READS, RESULTS, WRITES, calls_in
from application.use_cases.concept_tool_text import results_question as results_text
from bootstrap.concept_tools import ConceptPlace
from contracts.concept_dto import ConceptCallView
from contracts.web_dto import WebMessageView, WebTaskView
from core.tools.json_text_parser import JsonTextParser
from infrastructure.persistence import concept_work_store as calls
from infrastructure.persistence import web_task_store as store

MAX_STEPS = 6
ORIGIN = "concept:"


@final
class ConceptWork:
    def __init__(self, place: ConceptPlace, notify: Callable[[], int]) -> None:
        self._place = place
        self._notify = notify

    async def answered(self, task: WebTaskView) -> None:
        """Note the calls of the last answer, run the reads and report if nothing waits."""
        with self._place.resources.reads.connection() as connection:
            messages = store.list_messages(connection, task.task_id)
        last = messages[-1] if messages else None
        if last is None or last.role != "answer":
            return
        found: list[tuple[str, str, str, str]] = []
        for tool, args in calls_in(last.text):
            if tool in READS:
                state, result = await self._place.run(tool, args)
            elif tool in WRITES:
                state, result = "pending", ""
            else:
                state, result = "failed", f"Нет такого инструмента: {tool}"
            found.append((tool, json.dumps(args, ensure_ascii=False), state, result))
        if not found:
            return
        slug = task.origin_session.removeprefix(ORIGIN)
        added = await self._place.resources.writer.submit(lambda connection: calls.add_calls(
            connection, slug, task.task_id, last.message_id, found))
        if added:
            _ = await self.report(task.task_id)

    async def decide(self, call: ConceptCallView, apply: bool) -> None:
        if apply:
            args = JsonTextParser(call.args).parse()
            state, result = await self._place.run(call.tool, args if isinstance(args, dict) else {})
            state = "applied" if state == "done" else state
        else:
            state, result = "rejected", "Человек отклонил это изменение."
        await self._place.resources.writer.submit(
            lambda connection: calls.finish_call(connection, call.call_id, state, result))
        _ = await self.report(call.task_id)

    async def report(self, task_id: str, question: str = "") -> bool:
        """Send the results that wait, with ``question`` of a person after them."""
        with self._place.resources.reads.connection() as connection:
            task = store.find_task(connection, task_id)
            noted = calls.task_calls(connection, task_id)
            messages = store.list_messages(connection, task_id)
        if task is None or (not question and any(item.state == "pending" for item in noted)):
            return False
        fresh = [item for item in noted if not item.reported and item.state != "pending"]
        if not question and (not fresh or _steps(messages) >= MAX_STEPS):
            return False
        parts = [results_text(tuple((item.tool, item.state, item.result) for item in fresh))
                 ] if fresh else []
        if question:
            parts.append(f"Сообщение человека:\n\n{question}" if fresh else question)
        text = "\n\n".join(parts)
        sent = structs.replace(task, prompt=text, hold="")

        def write(connection: sqlite3.Connection) -> None:
            calls.mark_reported(connection, [item.call_id for item in fresh])
            store.ask(connection, sent, text)

        await self._place.resources.writer.submit(write)
        _ = self._notify()
        return True


def _steps(messages: tuple[WebMessageView, ...]) -> int:
    """Questions of results sent in a row since a person last asked."""
    count = 0
    for item in reversed(messages):
        if item.role != "question":
            continue
        if not item.text.startswith(RESULTS):
            break
        count += 1
    return count
