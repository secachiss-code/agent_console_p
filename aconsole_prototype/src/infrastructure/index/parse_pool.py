"""Read and parse files of all projects with one limit on what waits in memory.

A slot covers a few files from the moment they are read until they are written,
so the files in flight never exceed ``FILES`` for the whole daemon. One file is
at most 1 MiB, which also limits the sources in flight to ``FILES`` MiB.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from itertools import batched
from typing import final

FILES = 64
_SLICE = 4  # files of one task: fewer trips through the event loop


@final
class ParsePool:
    def __init__(self, workers: int | None = None) -> None:
        self._threads = ThreadPoolExecutor(
            workers or os.process_cpu_count() or 1, thread_name_prefix="index")
        self._slots = asyncio.Semaphore(FILES // _SLICE)

    async def read[T](
        self, work: Callable[[Sequence[str]], list[T]], paths: Sequence[str],
    ) -> AsyncGenerator[list[T]]:
        """Yield results as they get ready; asking for more means they are written."""
        loop = asyncio.get_running_loop()
        left = batched(paths, _SLICE, strict=False)
        following = next(left, None)
        running: set[asyncio.Future[list[T]]] = set()
        held = 0
        try:
            while following is not None or running:
                # Whoever has nothing in progress waits for the slots of other projects.
                while following is not None and not (running and self._slots.locked()):
                    _ = await self._slots.acquire()
                    held += 1
                    running.add(loop.run_in_executor(self._threads, work, following))
                    following = next(left, None)
                done, running = await asyncio.wait(
                    running, return_when=asyncio.FIRST_COMPLETED)
                ready = [item for task in done for item in task.result()]
                finished = len(done)
                done.clear()
                if ready:
                    yield ready
                    del ready
                held -= finished
                self._release(finished)
        finally:
            for task in running:
                _ = task.cancel()
            self._release(held)

    def close(self) -> None:
        self._threads.shutdown(wait=False, cancel_futures=True)

    def _release(self, count: int) -> None:
        for _ in range(count):
            self._slots.release()
