"""The text of a person's question for one site: only what this site does not know yet.

The memory of a conversation belongs to AConsole. A site that comes in gets the
skills, the tools and the conversation; a site that is taken up again gets what
it has missed; otherwise the question goes alone.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Mapping
from typing import Final, NamedTuple

from application.use_cases.token_estimate import estimate_tokens
from application.use_cases.web_handoff import Turn, handoff
from application.use_cases.web_question_dto import WebQuestion
from application.use_cases.web_tool_text import intro, results_text, without_calls
from application.use_cases.web_work_dto import SavedCall
from contracts.web_dto import WebSkill, WebTaskView
from contracts.web_work_dto import WebSent
from infrastructure.persistence import web_file_store as files
from infrastructure.persistence import web_question_store as questions
from infrastructure.persistence import web_work_store as store
from infrastructure.persistence.web_sql import now_ms
from infrastructure.persistence.web_thread_store import Said, unseen

type Compose = Callable[[sqlite3.Connection, WebTaskView, WebQuestion], tuple[str, str]]
BUDGET_BYTES: Final = 200_000
"""Below the 256 KiB of one WebSocket command, its envelope included."""
MAX_FILES: Final = 10
MAX_FILES_BYTES: Final = 20 * 1024 * 1024
_RESULTS_CHARS: Final = 60_000
_GO_ON = "Продолжай. Если инструменты больше не нужны, ответь на вопрос пользователя."


class _Frame(NamedTuple):
    text: str
    name: str
    skills: int
    tools: int


def ours(task: WebTaskView) -> bool:
    """Dialogs of a person; agents and concepts have an origin and their own rules."""
    return task.origin_session == ""


def composer(skills: Mapping[str, WebSkill], sites: Mapping[str, str]) -> Compose:
    def compose(connection: sqlite3.Connection, task: WebTaskView, question: WebQuestion,
                ) -> tuple[str, str]:
        """The text, ``("", "wait")`` while tools run, or a reason to hold the question."""
        if store.busy(connection, task.task_id):
            return "", "wait"
        results = store.unsent(connection, task.task_id, question.question_id)
        service = question.turn == "tool_results"
        if service and not results:
            _ = questions.move(connection, question, "cancel", "nothing_to_send")
            return "", "wait"
        # Without a link to the dialog the next question opens a new chat of the site.
        seen = store.reached(connection, task.task_id, question.seq) if task.session_url else None
        frame = _frame(connection, task, skills, seen)
        # Results answer the site's own request: what others said waits for a question.
        said = () if service and seen else unseen(
            connection, task.task_id, seen[0] if seen else -1, own=seen is None)
        text = handoff([_turn(item, sites) for item in said if not _service(item)],
                       "" if service else question.text, again=seen is not None)
        history = estimate_tokens(text) - estimate_tokens(question.text) if said else 0
        block = _results(results)
        if block:
            text = f"{block}\n\nСообщение пользователя:\n\n{text}" if text else \
                f"{block}\n\n{_GO_ON}"
        if frame.text:
            text = f"{frame.text}\n\n## Задача\n\n{text}"
        if len(text.encode()) > BUDGET_BYTES:
            return "", "payload_too_large"
        store.save_text(connection, question, text,
                        seen[0] if service and seen else now_ms(), frame.name, WebSent(
                            question=0 if service else estimate_tokens(question.text),
                            history=max(0, history), skills=frame.skills, tools=frame.tools,
                            results=estimate_tokens(block)))
        store.bind(connection, results, question.question_id)
        _take_files(connection, task, question, said, results)
        return text, ""

    return compose


def _frame(
    connection: sqlite3.Connection, task: WebTaskView, skills: Mapping[str, WebSkill],
    seen: tuple[int, str] | None,
) -> _Frame:
    """Skills and tools this site was not told, and the name of everything it then knows."""
    options = store.options(connection, task.session_id)
    names = dict.fromkeys((*options.skills, *((task.skill_id,) if seen is None else ())))
    chosen = {f"{name}:{skills[name].version}": skills[name] for name in names if name in skills}
    known = set(seen[1].split()) if seen else set[str]()
    bodies = "\n\n".join(skill.body for key, skill in chosen.items() if key not in known)
    rules = intro(skill for name, skill in skills.items() if name not in names) \
        if options.tools and "tools" not in known else ""
    # A skill told once stays known, so switching it off and on does not send it again.
    told = known | set(chosen) | ({"tools"} if options.tools else set[str]())
    return _Frame("\n\n".join(part for part in (bodies, rules) if part), " ".join(sorted(told)),
                  estimate_tokens(bodies), estimate_tokens(rules))


def _service(item: Said) -> bool:
    return item.role == "question" and item.turn == "tool_results"


def _turn(item: Said, sites: Mapping[str, str]) -> Turn:
    text = without_calls(item.text) if item.role == "answer" else item.text
    # Ids of old questions repeat between dialogs.
    ident = f"{item.task_id}:{item.question_id}"
    return Turn(item.role, ident, sites.get(item.provider_id, item.provider_id), text)


def _results(results: tuple[SavedCall, ...]) -> str:
    shown: list[tuple[str, str, str]] = []
    left = _RESULTS_CHARS
    for place, (_, call) in enumerate(results):
        share = left // (len(results) - place)
        text = call.result if len(call.result) <= share else (
            f"{call.result[:share]}\n…(обрезано: запросите меньшую часть)")
        left -= len(text)
        shown.append((f"{call.tool} {call.args_json}", call.state, text))
    return results_text(shown) if shown else ""


def _take_files(
    connection: sqlite3.Connection, task: WebTaskView, question: WebQuestion,
    said: tuple[Said, ...], results: tuple[SavedCall, ...],
) -> None:
    """A picture shown to another model goes to this one too, as the same file."""
    left = MAX_FILES_BYTES - sum(item.size for item in files.attached(
        connection, task.task_id, question.question_id, own=True))
    wanted = [call.file_id for _, call in results if call.file_id]
    for item in reversed(said):
        if item.role == "question":
            wanted += [file.file_id for file in files.attached(
                connection, item.task_id, item.question_id, own=True)]
        else:
            wanted += [file.file_id for file in files.received(
                connection, item.task_id, item.question_id)]
    chosen: list[str] = []
    for file in dict.fromkeys(wanted):
        size = files.size_of(connection, file)
        if size and size <= left and len(chosen) < MAX_FILES:
            chosen.append(file)
            left -= size
    files.attach(connection, task.task_id, question.question_id, chosen, own=False)
