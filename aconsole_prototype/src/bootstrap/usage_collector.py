"""Move token usage of bound provider sessions into the project database, once per project.

Events are saved with the next position, so a repeated or interrupted read adds nothing
twice; ``recover`` finishes what an earlier daemon did not read to the end.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from pathlib import Path
from typing import final

from bootstrap.settings_lease import SettingsLease
from infrastructure.agents.opencode_permission_client import OpenCodePermissions
from infrastructure.agents.opencode_private_server import OpenCodeServer
from infrastructure.agents.opencode_usage import child_sessions, read_session
from infrastructure.agents.usage_log_dto import (
    StoredUsageSource,
    UsageBatch,
    UsageCursor,
    UsageLogKind,
    UsageSource,
)
from infrastructure.agents.usage_log_locator import claude_subagents, log_path
from infrastructure.agents.usage_log_reader import read_log
from infrastructure.agents.usage_source_error import UsageSourceError
from infrastructure.persistence.cache_policy_store import read_policy
from infrastructure.persistence.project_db_registry import ProjectResources
from infrastructure.persistence.quota_snapshot_store import save_windows
from infrastructure.persistence.usage_source_store import (
    bind_source,
    claude_sessions,
    find_source,
    import_legacy,
    legacy_sources,
    mark_unlinked,
    save_batch,
    save_failure,
    unread_sources,
)
from infrastructure.pty.local_pty_launch import LocalPtyLaunch

_LOG = logging.getLogger(__name__)


@final
class UsageCollector:
    def __init__(self, resources: ProjectResources, root: Path, settings: SettingsLease) -> None:
        self._resources = resources
        self._project = resources.project_id
        self._root = root
        self._settings = settings
        self._locks: defaultdict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
        self._recovery: asyncio.Task[None] | None = None

    def start(self) -> None:
        if self._recovery is None:
            self._recovery = asyncio.create_task(
                self.recover(), name=f"usage-recovery-{self._project}")

    @property
    def recovering(self) -> bool:
        return self._recovery is not None and not self._recovery.done()

    async def close(self) -> None:
        if self._recovery is not None:
            _ = self._recovery.cancel()
            _ = await asyncio.gather(self._recovery, return_exceptions=True)

    async def bind(self, source: UsageSource, client: OpenCodePermissions | None = None) -> None:
        known = await self._find(source)
        if known is not None and known.source.session_id != source.session_id:
            _ = await self.sync(known.source, client)
        await self._resources.writer.submit(lambda connection: bind_source(connection, source))

    async def unlinked(self, session: str, agent: str, why: str) -> None:
        await self._resources.writer.submit(
            lambda connection: mark_unlinked(connection, session, agent, why))

    async def sync(
        self, source: UsageSource, client: OpenCodePermissions | None = None, *,
        final_read: bool = False, abandoned: bool = False,
        profile: tuple[str, int] | None = None,
    ) -> bool:
        """Read ``source`` to its end. ``False``: it could not be read or is unfinished.

        ``final_read``: the CLI is gone; ``abandoned``: a started message never ends."""
        async with self._locks[(source.kind.value, source.provider_session_id)]:
            while True:
                known = await self._find(source)
                if known is None:
                    return False
                try:
                    batch = await asyncio.to_thread(
                        _read, known.source, self._project, known.cursor, client)
                except UsageSourceError as error:
                    await self._fail(known, error)
                    return False
                for at, windows in batch.quota:
                    if profile is not None and at >= profile[1]:
                        save_windows(self._settings.connection, profile[0], "codex_rollout",
                                     windows, at)
                done = final_read and not batch.more and (abandoned or not batch.unfinished)
                state = "rotated" if batch.cursor.gap else "read"
                if batch.cursor != known.cursor or batch.events or known.state != state \
                        or done != known.complete:
                    keep = read_policy(self._settings.connection, self._project)
                    _ = await self._resources.writer.submit(
                        lambda connection, owner=known.source, read=batch, end=done,
                        diagnose=keep.diagnostics_enabled: save_batch(
                            connection, self._project, owner, read, complete=end,
                            diagnostics=diagnose))
                if not batch.more:
                    return not batch.unfinished

    async def children(
        self, parent: UsageSource, client: OpenCodePermissions | None,
    ) -> tuple[UsageSource, ...]:
        """Bind the provider sessions of the subagents of ``parent``."""
        found = await asyncio.to_thread(claude_subagents, parent) if client is None else tuple(
            UsageSource(kind=parent.kind, provider_session_id=ident,
                        session_id=parent.session_id, executable=parent.executable)
            for ident in await asyncio.to_thread(
                child_sessions, client, parent.provider_session_id))
        for source in found:
            if await self._find(source) is None:
                await self.bind(source)
        return found

    async def recover(self) -> None:
        """Import confirmed old bindings and read every source that was not finished."""
        try:
            old = legacy_sources(self._settings.connection, self._project)
            await self._resources.writer.submit(lambda connection: import_legacy(connection, old))
            unread = await self._resources.writer.submit(unread_sources)
            opencode: defaultdict[str, list[UsageSource]] = defaultdict(list)
            for item in unread:
                if item.source.kind is UsageLogKind.OPENCODE_SESSION:
                    opencode[item.source.executable or ""].append(item.source)
                else:
                    _ = await self.sync(item.source, final_read=True)
            for parent in await self._resources.writer.submit(claude_sessions):
                for child in await self.children(parent, None):
                    _ = await self.sync(child, final_read=True)
            for executable, sources in opencode.items():
                await self._recover_opencode(executable, sources)
        except Exception:
            _LOG.exception("could not finish reading the usage of project %s", self._project)

    async def _recover_opencode(self, executable: str, sources: list[UsageSource]) -> None:
        """OpenCode keeps its sessions; a short-lived server of the same CLI returns them."""
        server = OpenCodeServer(LocalPtyLaunch(self._root, Path(executable)))
        try:
            started = await server.start()
        except OSError:
            started = False
        try:
            if not started:
                for source in sources:
                    await self._resources.writer.submit(
                        lambda connection, lost=source: save_failure(
                            connection, lost, "unavailable", "The OpenCode server did not start"))
                return
            client, queue, seen = server.client(), list(sources), set[str]()
            while queue:
                source = queue.pop()
                if source.provider_session_id in seen:
                    continue
                seen.add(source.provider_session_id)
                try:
                    queue.extend(await self.children(source, client))
                except UsageSourceError as error:
                    _LOG.warning("usage of %s: %s", source.provider_session_id, error.detail)
                _ = await self.sync(source, client, final_read=True, abandoned=True)
        finally:
            await server.stop()

    async def _find(self, source: UsageSource) -> StoredUsageSource | None:
        return await self._resources.writer.submit(
            lambda connection: find_source(connection, source.kind, source.provider_session_id))

    async def _fail(self, known: StoredUsageSource, error: UsageSourceError) -> None:
        """A log that never existed is still expected; one that vanished is unavailable."""
        waiting = error.missing and known.cursor == UsageCursor()
        state = "linked" if waiting else "unavailable"
        if (state, error.detail) != (known.state, known.detail):
            await self._resources.writer.submit(
                lambda connection: save_failure(connection, known.source, state, error.detail))


def _read(
    source: UsageSource, project: str, cursor: UsageCursor, client: OpenCodePermissions | None,
) -> UsageBatch:
    if source.kind is not UsageLogKind.OPENCODE_SESSION:
        return read_log(source, log_path(source), project, cursor)
    if client is None:
        raise UsageSourceError("The OpenCode server is not running")
    return read_session(client, source, project, cursor)
