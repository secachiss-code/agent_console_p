"""Which CLI profiles are busy fixing findings, per project, for the whole daemon.

While a batch of fixes works with a CLI, the same CLI is frozen in every
session of the project: it must not be started, stopped, typed into or
chosen. The person would share its limits and its account with the fix and
could change files the fix is about to apply. The freeze lasts the whole
running batch, not one attempt, so it does not thaw between two fixes.

Two sources make a profile busy: the queue claims the profiles of its
running batches (``claim``), and a model slot holds its profile while an
agent works (``holding``), so an attempt that outlives its batch's state is
still covered. The terminals read ``held`` before they start, stop or pass
input to a CLI.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Generator, Iterable
from contextlib import contextmanager

_HELD: dict[str, Counter[str]] = {}
_CLAIMED: dict[str, frozenset[str]] = {}


@contextmanager
def holding(project: str, profile: str) -> Generator[None]:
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


def claim(project: str, profiles: Iterable[str]) -> None:
    """The profiles the running batches of ``project`` work with now; replaces the last claim."""
    if not project:
        return
    busy = frozenset(name for name in profiles if name)
    if busy:
        _CLAIMED[project] = busy
    else:
        _ = _CLAIMED.pop(project, None)


def held(project: str) -> frozenset[str]:
    return frozenset(_HELD.get(project, ())) | _CLAIMED.get(project, frozenset())


def refusal(profile: str) -> str:
    return (f"CLI {profile} сейчас исправляет замечания проекта: запуск, остановка, ввод и "
            + "выбор недоступны, пока идёт партия. Поставьте партию на паузу или дождитесь её.")
