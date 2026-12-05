"""One Ingest start/stop gate per running event loop."""

from __future__ import annotations

import asyncio
import threading
import weakref


class IngestGates:
    """Keep an asyncio lock per feature without binding it to an old loop."""

    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, name: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._guard:
            gates = self._by_loop.get(loop)
            if gates is None:
                gates = {}
                self._by_loop[loop] = gates
            gate = gates.get(name)
            if gate is None:
                gate = asyncio.Lock()
                gates[name] = gate
            return gate


__all__ = ["IngestGates"]
