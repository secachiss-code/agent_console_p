"""The CLI agents working at once: as many as the setting allows, each in a stable slot.

A fix asks for a slot only when it needs the agent; the safe fix of the
analyzer needs none. The slot number names the copy folder, so the agent
sees the same working directory from fix to fix and the prompt cache keeps
its prefix. The limit is read again while fixes wait, so a changed setting
applies without a restart.
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from typing import final

from bootstrap.fix_agent_hold import holding
from infrastructure.persistence.fix_settings_store import MODEL_MAX

_RECHECK_S = 1.0


@final
class FixModelSlots:
    def __init__(self, limit: Callable[[], int], project: str = "") -> None:
        """While a slot is held, its CLI profile is busy in ``project`` (``fix_agent_hold``)."""
        self._limit = limit
        self._project = project
        self._used: set[int] = set()
        self._freed = asyncio.Event()

    @property
    def limit(self) -> int:
        return max(1, min(MODEL_MAX, self._limit()))

    @property
    def busy(self) -> int:
        return len(self._used)

    @asynccontextmanager
    async def slot(self, profile: str = "") -> AsyncGenerator[int]:
        while len(self._used) >= self.limit:
            self._freed.clear()
            try:
                _ = await asyncio.wait_for(self._freed.wait(), _RECHECK_S)
            except TimeoutError:
                pass  # The setting may have grown meanwhile.
        number = next(index for index in itertools.count() if index not in self._used)
        self._used.add(number)
        try:
            with holding(self._project, profile):
                yield number
        finally:
            self._used.discard(number)
            self._freed.set()
