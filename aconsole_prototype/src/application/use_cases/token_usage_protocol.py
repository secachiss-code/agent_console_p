"""Project telemetry port used by ``RecordTokenUsage``.

``insert_if_absent`` runs inside the project writer transaction and uses
``ON CONFLICT(event_fingerprint) DO NOTHING``. ``True`` means this call
committed a new row; ``False`` means the fingerprint is already committed.
``find_by_fingerprint`` reads the committed row and ``usage_totals`` projects
committed rows for one project.
"""

from __future__ import annotations

from typing import Protocol

from application.use_cases.token_usage_event import TokenUsageEvent
from application.use_cases.usage_totals import UsageTotals


class TokenUsageTelemetry(Protocol):
    """D16 persistence port over one project's writer and read pool."""

    async def insert_if_absent(
        self,
        fingerprint: str,
        event: TokenUsageEvent,
    ) -> bool:
        """Store one event unless its fingerprint already exists."""
        ...

    async def find_by_fingerprint(
        self,
        fingerprint: str,
    ) -> TokenUsageEvent | None:
        """Return the committed row for ``fingerprint``, if any."""
        ...

    async def usage_totals(self, project_id: str) -> UsageTotals:
        """Project committed rows for ``project_id``."""
        ...


__all__ = ["TokenUsageTelemetry"]
