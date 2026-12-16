"""One question of a web dialog as the queue keeps it."""

from __future__ import annotations

import hashlib

import msgspec


class WebQuestion(msgspec.Struct, frozen=True, kw_only=True):
    task_id: str
    question_id: str
    seq: int
    turn: str
    state: str
    reason: str
    prompt: str
    """The text prepared for the site; fixed for the attempt that holds it."""
    attempt_id: str
    granted: bool
    answer_id: str
    base_revision: int
    resolution: str
    """The last decision of a person applied to it, so a repeat returns its outcome."""
    approval: str = ""
    """What lets a question of an agent go: ``free``, ``run`` or ``person``."""
    text: str = ""
    """What the person or the agent asked, without the frame of a skill or of tools."""


class NewQuestion(msgspec.Struct, frozen=True, kw_only=True):
    question_id: str
    text: str
    prompt: str
    turn: str
    state: str
    reason: str = ""
    base_revision: int = 0
    approval: str = ""
    request_owner: str = ""
    request_id: str = ""
    request_digest: str = ""


def digest(*parts: str) -> str:
    """Names a request or an answer by its content, for repeats with the same key."""
    hashed = hashlib.sha256()
    for part in parts:
        hashed.update(part.encode())
        hashed.update(b"\0")
    return hashed.hexdigest()
