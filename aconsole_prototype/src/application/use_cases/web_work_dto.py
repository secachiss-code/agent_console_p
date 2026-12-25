"""Tools of a web model on their way from an answer to the next question."""

from __future__ import annotations

from typing import NamedTuple


class Call(NamedTuple):
    tool: str
    args_json: str
    state: str
    result: str
    file_id: str = ""


class SavedCall(NamedTuple):
    call_id: str
    call: Call


class Work(NamedTuple):
    task_id: str
    question_id: str
    answer_id: str
    text: str
