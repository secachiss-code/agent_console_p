"""Which CLI profiles are busy fixing findings, per project, for the whole daemon.

While an agent fixes a copy, the same CLI must not be started or typed into
in a session of the project: the person would share its limits and its
account with the fix and could change files the fix is about to apply. The
terminals read this before they start a CLI or pass input on.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager

_HELD: dict[str, Counter[str]] = {}


@contextmanager
def holding(project: str, profile: str) -> Iterator[None]:
    """Hold ``profile`` busy in ``project`` while the block runs."""
    if not project or not profile:
        yield
        return
    held = _HELD.setdefault(project, Counter())
    held[profile] += 1
    try:
        yield
    finally:
        held[profile] -= 1
        if held[profile] <= 0:
            del held[profile]


def held(project: str) -> frozenset[str]:
    return frozenset(_HELD.get(project, ()))


def refusal(profile: str) -> str:
    return (f"CLI {profile} сейчас исправляет замечания проекта: запуск и ввод недоступны "
            + "до конца попытки. Поставьте партию на паузу или дождитесь её.")
