"""The writer port behind ``HookIngest.accept``.

The authenticated tab owns the project and tab id. The writer receives the
typed event only after T03 and body validation, and must implement the
durable key ``(tab_id, provider_event_id)``. A repeated delivery with the
same digest returns the first receipt; another digest under that key raises
``INVALID_PARAMS`` with ``details.check == "digest"``. Usage events delegate
that decision to D16 and other event types to their broker.
"""

from __future__ import annotations

from typing import Protocol

from presentation.transport.hook_ingest_dto import (
    AuthenticatedTab,
    DecodedHookEvent,
    HookReceipt,
)


class HookEventWriter(Protocol):
    """Record one typed hook event under its authenticated tab."""

    async def record(
        self,
        tab: AuthenticatedTab,
        event: DecodedHookEvent,
    ) -> HookReceipt:
        """Return the committed receipt or a replay of the first one."""
        ...


__all__ = ["HookEventWriter"]
