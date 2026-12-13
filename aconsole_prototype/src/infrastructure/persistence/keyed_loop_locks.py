"""One asyncio lock per key, per running event loop."""

from __future__ import annotations

import asyncio
import threading
import weakref
from typing import final


@final
class KeyedLoopLocks:
    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, key: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._guard:
            return self._by_loop.setdefault(loop, {}).setdefault(key, asyncio.Lock())
