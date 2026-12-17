"""Own the open projects of the daemon: one entry per project id.

A folder is opened once however many windows ask for it; different folders
open in parallel. An entry holds its slot from the request to open until its
SQLite thread has ended, see ``project_closing``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import final

from application.use_cases.read_app_snapshot import Principal
from bootstrap.app_config import AppConfig
from bootstrap.browser_access import LOCAL, BrowserAccess
from bootstrap.browser_errors import busy, foreign, invalid
from bootstrap.browser_gateway import event_epoch
from bootstrap.browser_paths import folder
from bootstrap.browser_workspace import BrowserWorkspace
from bootstrap.project_closing import ProjectClosing
from bootstrap.project_entry_dto import ProjectEntry, ProjectHooks, ProjectPhase
from bootstrap.project_idle import PASSIVE, ProjectIdle
from bootstrap.settings_lease import SettingsLease
from core.errors.aconsole_error import AconsoleError
from infrastructure.persistence.browser_setup_store import save_selection, selected_root
from infrastructure.persistence.local_workspace import project_id_for, register_root

type BuildWorkspace = Callable[[str, Path, str], BrowserWorkspace]

_LOG = logging.getLogger(__name__)
_CLOSE_WAIT_S = 5.0
_REPORT_RESERVE_S = 0.25


@final
class BrowserProjects:
    def __init__(
        self, config: AppConfig, settings: SettingsLease, access: BrowserAccess,
        build: BuildWorkspace, hooks: ProjectHooks | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._settings = settings
        self._access = access
        self._build = build
        given = hooks or ProjectHooks()
        # The stop of the daemon is not a closing: windows keep what they show.
        self._hooks = replace(given, changed=lambda: self.stopping or given.changed())
        self.stopping = False
        self.limit = config.max_open_projects or max(2, min(8, (os.process_cpu_count() or 1) // 2))
        self.entries: dict[str, ProjectEntry] = {}
        self._closing = ProjectClosing(self._hooks, self._released)
        self.idle = ProjectIdle(self._hooks, lambda: self.entries.values(), self.begin_close, clock)
        access.epoch_of = self.epoch_of

    def initial_root(self) -> Path | None:
        """The configured project, or else the one saved by the last opening."""
        root = self._config.project_root or selected_root(self._settings.connection)
        try:
            return None if root is None else folder(str(root))
        except AconsoleError:
            if self._config.project_root is None:
                return None
            raise

    async def open_initial(self) -> None:
        """A project that does not open leaves the daemon running with the project list."""
        if (root := self.initial_root()) is None:
            return
        with self._settings.connection as settings:
            _ = register_root(settings, root, self._config.settings_path)
        try:
            _ = await self.open(root, select=False)
        except AconsoleError as error:
            _LOG.error("%s", error.message)

    def epoch_of(self, project_id: str) -> str | None:
        """The generation a client may connect to, or ``None``."""
        if project_id == LOCAL:
            return self._config.epoch
        entry = self.entries.get(project_id)
        return entry.epoch if entry is not None and entry.admits else None

    def entry(self, principal: Principal) -> ProjectEntry:
        """The entry of exactly the generation the connection was made for."""
        if principal.project_id == LOCAL:
            raise invalid("Open a project folder first.")
        entry = self.entries.get(principal.project_id)
        if entry is None or entry.epoch != principal.epoch:
            raise foreign("This project was closed. Open it again.")
        if not entry.admits:
            raise busy("This project is closing.", "closing")
        return entry

    @contextmanager
    def guard(self, principal: Principal, method: str) -> Generator[None]:
        """Admit one command of a project connection and count it until it returns."""
        if principal.project_id == LOCAL:
            yield
            return
        entry = self.entry(principal)
        if work := method not in PASSIVE:
            self.idle.touch(entry)
        entry.commands += 1
        entry.work += work
        try:
            yield
        finally:
            entry.commands -= 1
            entry.work -= work

    async def open(self, root: Path, *, select: bool = True) -> ProjectEntry:
        """Return the entry once it is ready; a lost request does not stop the opening."""
        project_id = project_id_for(self._settings.connection, root)
        entry = self.entries.get(project_id)
        if entry is None:
            entry = self._reserve(project_id, root, select)
        elif entry.phase is ProjectPhase.CLOSING:
            raise busy("This project is still closing. Try again in a moment.", "closing")
        if entry.phase is ProjectPhase.OPENING and entry.opening is not None:
            await asyncio.shield(entry.opening)
        elif select:
            self._save(root, select=True)
            self._select(entry)
        self.idle.touch(entry)
        return entry

    def begin_close(self, entry: ProjectEntry) -> asyncio.Task[None]:
        task = self._closing.start(entry)
        if self._access.project_id == entry.project_id:
            left = [item for item in self.entries.values() if item.admits]
            self._select(max(left, key=lambda item: item.touched, default=None))
        return task

    def _reserve(self, project_id: str, root: Path, select: bool) -> ProjectEntry:
        if self.stopping:
            raise invalid("AConsole is shutting down.")
        if len(self.entries) >= self.limit:
            ends = [item.closes_at_ms for item in self.entries.values() if item.closes_at_ms]
            raise busy(f"{len(self.entries)} projects are open, the limit is {self.limit}. "
                       + "Close one of them and try again.", "limit", limit=self.limit,
                       next_release_ms=min(ends, default=None))
        epoch = event_epoch()
        entry = ProjectEntry(self._build(project_id, root, epoch), root, epoch, self.idle.clock())
        self.entries[project_id] = entry
        entry.opening = asyncio.create_task(self._open(entry, select), name=f"open-{project_id}")
        entry.opening.add_done_callback(lambda task: task.cancelled() or task.exception())
        _ = self._hooks.changed()
        return entry

    async def _open(self, entry: ProjectEntry, select: bool) -> None:
        try:
            await entry.workspace.open()
            if self.stopping:
                raise invalid("AConsole is shutting down.")
            self._save(entry.root, select=select)
        except Exception as error:
            # The slot is free again only when nothing of the attempt is left.
            _ = await asyncio.wait({self._closing.start(entry)}, timeout=_CLOSE_WAIT_S)
            raise invalid(f"Could not open project: {error}") from error
        # No await since the commit: the saved choice and the open project agree.
        entry.phase = ProjectPhase.OPEN
        self._select(entry)
        self.idle.start()
        _ = self._hooks.changed()

    def _save(self, root: Path, *, select: bool) -> None:
        """Save both in one step of the loop: an await inside the transaction
        would let another command on this shared connection commit it halfway."""
        with self._settings.connection as settings:
            _ = register_root(settings, root, self._config.settings_path)
            if select:
                save_selection(settings, root)

    def _select(self, entry: ProjectEntry | None) -> None:
        self._access.project_id = LOCAL if entry is None else entry.project_id
        self._access.project_root = None if entry is None else str(entry.root)

    def _released(self, entry: ProjectEntry) -> None:
        del self.entries[entry.project_id]

    async def close_before(self, deadline: float) -> None:
        """Close every project in parallel; name those that are not closed in time."""
        self.stopping = True
        self.idle.stop()
        while self.entries:  # An expired deadline still begins every closing, then stops waiting.
            tasks = {entry.opening if entry.phase is ProjectPhase.OPENING and entry.opening
                     else self.begin_close(entry) for entry in self.entries.values()}
            if (left := deadline - _REPORT_RESERVE_S - asyncio.get_running_loop().time()) <= 0:
                break
            _ = await asyncio.wait(tasks, timeout=left, return_when=asyncio.FIRST_COMPLETED)
        if late := [self._closing.describe(entry) for entry in self.entries.values()]:
            raise TimeoutError("not closed in time: " + "; ".join(late))
