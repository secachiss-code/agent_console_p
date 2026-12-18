"""What one agent launch needs of the context settings: detail, conditional reads, cache, ledger.

«Экономия контекста» chooses the default detail of findings and file answers.
The caching policy decides whether a repeated answer may come back as
``unchanged`` and what the launch passes to the CLI. Both are read at every
call, so a change in the settings applies to running agents at once.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import final

from bootstrap import cache_policy_service as caching
from bootstrap.settings_lease import SettingsLease
from infrastructure.persistence.cache_db import CacheDb
from infrastructure.persistence.context_delivery_store import context_economy, insert_delivery
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_LOG = logging.getLogger(__name__)


@final
class ContextEconomy:
    def __init__(
        self, project: str, session: str, settings: SettingsLease, writer: SqliteWriterThread,
        cache: CacheDb | None = None, reads: SqliteReadPool | None = None,
    ) -> None:
        self._project = project
        self._session = session
        self._settings = settings
        self._writer = writer
        self.cache = cache
        self._reads = reads
        self.profile = ""
        self.token: object = object()
        """Names the latest launch; its end forgets only that launch."""

    def default_detail(self) -> str:
        """Read at every call: turning the setting on or off applies to running agents."""
        return "compact" if context_economy(self._settings.connection, self._project) else "full"

    def conditional(self) -> bool:
        """Whether an answer equal to ``if_none_match`` may come back as ``unchanged``."""
        return caching.conditional_reads(self._settings, self._project, self.profile)

    async def launch(
        self, profile: str, executable: Path, model: str = "",
    ) -> tuple[dict[str, object], dict[str, object]]:
        """Claude settings and OpenCode config keys of the caching policy for this launch;
        ``model`` brings the overrides of the model the launch is known to use."""
        self.profile = profile
        self.token = token = object()
        chosen = caching.policy(self._settings, self._project)
        if self.cache is not None:
            caching.apply_local(self.cache, chosen)
        if self._reads is None:
            return {}, {}
        try:
            return await caching.launch_settings(
                self._settings, self._reads, self._project, self._session, profile, executable,
                token, model)
        except Exception:
            _LOG.exception("could not apply the caching policy to session %s", self._session)
            return {}, {}

    def ended(self, token: object) -> None:
        caching.ended(self._project, self._session, token)

    async def delivered(
        self, tool: str, mode: str, size: int, truncated: bool, *, unchanged: bool = False,
    ) -> None:
        """Record one answer as sent; a failed record never fails the answer."""
        try:
            await self._writer.submit(lambda connection: insert_delivery(
                connection, self._session, tool, mode, size, truncated, unchanged=unchanged))
        except Exception:
            _LOG.exception("could not record a delivery of session %s", self._session)
