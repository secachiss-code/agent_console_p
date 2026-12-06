"""Per-project asyncio gates for explicit E3 diagnostic commands."""

from __future__ import annotations

import asyncio
import threading
import weakref


class DiagnosticGates:
    """One asyncio lock per project, per running event loop."""

    def __init__(self) -> None:
        self._guard: threading.Lock = threading.Lock()
        self._by_loop: weakref.WeakKeyDictionary[
            asyncio.AbstractEventLoop, dict[str, asyncio.Lock]
        ] = weakref.WeakKeyDictionary()

    def __getitem__(self, project_id: str) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        with self._guard:
            gates = self._by_loop.get(loop)
            if gates is None:
                gates = {}
                self._by_loop[loop] = gates
            gate = gates.get(project_id)
            if gate is None:
                gate = asyncio.Lock()
                gates[project_id] = gate
            return gate


__all__ = ["DiagnosticGates"]
