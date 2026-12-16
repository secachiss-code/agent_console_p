"""What the next question of a web model on a concept is made of."""

from __future__ import annotations

from typing import NamedTuple


class Result(NamedTuple):
    tool: str
    state: str
    text: str
    kind: str
    """``file`` when ``text`` holds the content of a project file."""


class Context(NamedTuple):
    title: str
    markdown: str
    revision: int
    files: bool
    first: bool
    """No question of this dialog has reached the site yet: the model learns the tools."""
    changed: bool
    """The concept changed since the model last saw it."""
