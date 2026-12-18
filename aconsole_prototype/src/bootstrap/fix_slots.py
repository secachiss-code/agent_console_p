"""The fixes running at once: a task per fix, a copy slot per task.

Safe fixes of the analyzers cost no limits, so more fixes run than agents may:
a fix that needs the agent waits for one of its slots (``FixModelSlots``)
while the others go on. Two fixes of one file never run together: the later
one would only meet a changed file when it applies.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from typing import final

from contracts.finding_fix_dto import FixItem

AUTO_EXTRA = 4
"""Fixes that may run beyond the agents: safe fixes and fixes waiting for an agent."""


@final
class FixSlots:
    def __init__(self) -> None:
        self.tasks: dict[str, asyncio.Task[FixItem]] = {}
        self._held: dict[str, tuple[str, int, str]] = {}
        """fix id → batch id, slot, file."""

    def __len__(self) -> int:
        return len(self.tasks)

    def pick(self, queued: Iterable[FixItem], cap: int) -> list[tuple[FixItem, int]]:
        """The queued fixes that may start now, each with its free slot, ``cap`` at most."""
        chosen: list[tuple[FixItem, int]] = []
        files = {path for _, _, path in self._held.values()}
        used = {slot for _, slot, _ in self._held.values()}
        for item in queued:
            if len(self._held) + len(chosen) >= cap:
                break
            if item.target.path in files:
                continue
            slot = next(index for index in range(cap + len(used) + 1) if index not in used)
            used.add(slot)
            chosen.append((item, slot))
            files.add(item.target.path)
        return chosen

    def hold(self, item: FixItem, slot: int, task: asyncio.Task[FixItem]) -> None:
        self.tasks[item.fix_id] = task
        self._held[item.fix_id] = (item.batch_id, slot, item.target.path)

    def free(self, fix_id: str) -> None:
        _ = self.tasks.pop(fix_id, None)
        _ = self._held.pop(fix_id, None)

    def of_batch(self, batch_id: str) -> list[asyncio.Task[FixItem]]:
        return [self.tasks[fix_id] for fix_id, (owner, _, _) in self._held.items()
                if batch_id in ("", owner) and fix_id in self.tasks]
