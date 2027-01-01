"""Find where links inside the project really lead.

The approval policy compares paths as text, so ``docs/notes`` stays inside the
project even when ``docs`` is a link to the home folder. This reader follows the
links on disk and reports the targets the text does not show.
"""

from __future__ import annotations

import os
import re
import shlex

from domain.policies.approval_paths import absolute, inside, is_agent_control, is_secret

_MAX_WORDS = 400
_BREAKS = re.compile(r"[;&|<>()\s]+")


def linked_targets(paths: tuple[str, ...], root: str) -> tuple[str, ...]:
    """Real targets that are outside the project, secret, or agent settings."""
    real_root = os.path.realpath(root)
    found: list[str] = []
    for path in paths:
        if path.startswith("/~"):
            continue
        real = os.path.realpath(path)
        if real == path:
            continue
        if inside(real, real_root):
            real = absolute(os.path.relpath(real, real_root), root)
        hides = not inside(real, root) and inside(path, root)
        hides = hides or (is_secret(real) and not is_secret(path))
        hides = hides or (is_agent_control(real) and not is_agent_control(path))
        if hides:
            found.append(real)
    return tuple(dict.fromkeys(found))


def linked_words(command: str, base: str, root: str) -> tuple[str, ...]:
    """The same for every word of a shell command that names an existing file."""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    parts = [part for word in words[:_MAX_WORDS] for part in (word, *_BREAKS.split(word))]
    values = {value for part in parts for value in (part, part.partition("=")[2])
              if value and not value.startswith("-") and "\0" not in value}
    paths = tuple(absolute(value, base) for value in sorted(values))
    return linked_targets(tuple(path for path in paths if os.path.lexists(path)), root)
