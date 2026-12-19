"""Follow the token usage of one launched CLI from its start to its exit.

The provider session is named by the CLI: Claude reports it through the
statusline, Codex through its ``SessionStart`` hook, and an OpenCode session
is created before the TUI joins it. Nothing here depends on an open browser.
"""

from __future__ import annotations

import asyncio
import logging
import urllib.parse
from collections.abc import Awaitable
from time import time_ns
from typing import final

from bootstrap.settings_lease import SettingsLease
from bootstrap.usage_collector import UsageCollector
from infrastructure.agents.claude_quota_capture import ClaudeQuotaCapture
from infrastructure.agents.opencode_permission_client import OpenCodePermissions
from infrastructure.agents.opencode_usage import create_session
from infrastructure.agents.usage_log_dto import UsageLogKind, UsageSource
from infrastructure.agents.usage_log_locator import daemon_path
from infrastructure.agents.usage_source_error import UsageSourceError
from infrastructure.persistence.quota_snapshot_store import save_windows
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_LOG = logging.getLogger(__name__)
_INTERVAL_S = 4.0


@final
class UsageTracker:
    def __init__(
        self, collector: UsageCollector, session_id: str, launch: LocalPtyLaunch | None,
        capture: ClaudeQuotaCapture | None, *, profile: str | None = None,
        settings: SettingsLease | None = None,
    ) -> None:
        self._collector = collector
        self._session = session_id
        self._executable = None if launch is None else str(launch.executable)
        self._on_host = launch is not None and launch.on_host
        self._capture = capture
        self._profile = profile
        self._started_ms = time_ns() // 1_000_000
        self._settings = settings
        self._client: OpenCodePermissions | None = None
        self._sources: dict[str, UsageSource] = {}
        self._poll_lock = asyncio.Lock()

    async def unlinked(self, agent: str, why: str) -> None:
        await self._collector.unlinked(self._session, agent, why)

    async def codex_started(self, provider_session: str, transcript: str | None) -> None:
        """The ``SessionStart`` hook: also sent after ``/new``, ``/clear`` and a resume."""
        path = str(daemon_path(transcript, on_host=self._on_host)) if transcript else None
        await self._link(UsageLogKind.CODEX_ROLLOUT, provider_session, path)

    async def claude_started(self, provider_session: str, transcript: str | None) -> None:
        if transcript:
            path = str(daemon_path(transcript, on_host=self._on_host))
            await self._link(UsageLogKind.CLAUDE_TRANSCRIPT, provider_session, path)

    async def open_opencode(self, client: OpenCodePermissions, resume: str = "") -> str | None:
        """Create the session of this tab on its private server and return its id."""
        if resume:
            path = "/api/session/" + urllib.parse.quote(resume, safe="")
            found = await asyncio.to_thread(client.request, "GET", path)
            ident = resume if isinstance(found, dict) else None
        else:
            ident = None
        if ident is None:
            # A saved conversation OpenCode no longer knows starts over instead of failing forever.
            ident = await asyncio.to_thread(create_session, client)
        if ident is None:
            await self.unlinked("opencode", "OpenCode did not create a session for this tab")
            return None
        self._client = client
        await self._link(UsageLogKind.OPENCODE_SESSION, ident, None)
        return ident

    async def follow(self, closed: Awaitable[object]) -> None:
        """Read in the background until the CLI exits, then once more to the end."""
        ended = asyncio.ensure_future(closed)
        try:
            while not ended.done():
                _ = await asyncio.wait({ended}, timeout=_INTERVAL_S)
                if not ended.done():
                    await self.poll()
        finally:
            await self.poll(final_read=True)

    async def poll(self, *, final_read: bool = False) -> None:
        """One pass over every provider session of this CLI. A failure waits for the next one."""
        async with self._poll_lock:
            try:
                if self._capture and self._profile and self._settings:
                    at, windows = self._capture.read_observation()
                    if at:
                        save_windows(self._settings.connection, self._profile, "claude_statusline",
                                     windows, at)
                for ident, path in self._capture.sessions() if self._capture else ():
                    await self._link(UsageLogKind.CLAUDE_TRANSCRIPT, ident, path)
                queue = list(self._sources.values())
                while queue:
                    source = queue.pop()
                    queue.extend(await self._new_children(source))
                    _ = await self._collector.sync(source, self._client, final_read=final_read,
                                                   profile=(self._profile, self._started_ms)
                                                   if self._profile else None)
            except Exception:
                _LOG.exception("could not read the usage of session %s", self._session)

    async def _new_children(
        self, source: UsageSource,
    ) -> list[UsageSource]:
        try:
            children = await self._collector.children(source, self._client)
        except UsageSourceError as error:
            _LOG.warning("usage of %s: %s", source.provider_session_id, error.detail)
            return []
        fresh = [child for child in children if child.provider_session_id not in self._sources]
        self._sources.update((child.provider_session_id, child) for child in fresh)
        return fresh

    async def _link(self, kind: UsageLogKind, ident: str, path: str | None) -> None:
        source = UsageSource(kind=kind, provider_session_id=ident, session_id=self._session,
                             path=path, executable=self._executable)
        if self._sources.get(ident) != source:
            await self._collector.bind(source, self._client)
            self._sources[ident] = source
