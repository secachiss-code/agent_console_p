"""What one agent launch needs of «Экономия контекста»: its default detail and a ledger."""

from __future__ import annotations

import logging
from typing import final

from bootstrap.settings_lease import SettingsLease
from infrastructure.persistence.context_delivery_store import context_economy, insert_delivery
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_LOG = logging.getLogger(__name__)


@final
class ContextEconomy:
    def __init__(
        self, project: str, session: str, settings: SettingsLease, writer: SqliteWriterThread,
    ) -> None:
        self._project = project
        self._session = session
        self._settings = settings
        self._writer = writer

    def default_detail(self) -> str:
        """Read at every call: turning the setting on or off applies to running agents."""
        return "compact" if context_economy(self._settings.connection, self._project) else "full"

    async def delivered(self, tool: str, mode: str, size: int, truncated: bool) -> None:
        """Record one answer as sent; a failed record never fails the answer."""
        try:
            await self._writer.submit(lambda connection: insert_delivery(
                connection, self._session, tool, mode, size, truncated))
        except Exception:
            _LOG.exception("could not record a delivery of session %s", self._session)
