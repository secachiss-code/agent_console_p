"""One order, for every project of the daemon, of web settings, revocations and clicks.

The settings of the sites live in the shared settings database, the questions in
the database of each project. A change of settings and the grant of a click
take the same lock, and the grant re-reads the settings under it: whichever
came first wins, and a click is never granted on a setting already withdrawn.
"""

from __future__ import annotations

import asyncio
import hashlib
from typing import final
from weakref import WeakKeyDictionary

from bootstrap.browser_approvals import BrowserApprovals
from bootstrap.settings_lease import SettingsLease
from bootstrap.web_dialog import automatic
from infrastructure.persistence.web_settings_store import WebSettings, load_web_settings
from infrastructure.web.web_catalog import WebAccountCatalog


@final
class WebCoordinator:
    def __init__(self, settings: SettingsLease) -> None:
        self._settings = settings
        self._lock: tuple[asyncio.AbstractEventLoop, asyncio.Lock] | None = None
        self.approvals: BrowserApprovals | None = None
        self.catalog = WebAccountCatalog()

    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        if self._lock is None or self._lock[0] is not loop:
            self._lock = (loop, asyncio.Lock())
        return self._lock[1]

    def settings(self) -> WebSettings:
        return load_web_settings(self._settings.connection)

    def auto_sites(self, settings: WebSettings) -> frozenset[str]:
        return frozenset(item.id for item in self.catalog.providers.values()
                         if automatic(item, settings))

    def live_runs(self) -> frozenset[str]:
        """Digests of the CLI runs that are still running."""
        approvals = self.approvals
        if approvals is None:
            return frozenset()
        return frozenset(run_digest(token) for token in approvals.launches)


def run_digest(token: str) -> str:
    """Names a CLI run in the database without keeping its secret token."""
    return hashlib.sha256(token.encode()).hexdigest()[:24]


_COORDINATORS: WeakKeyDictionary[SettingsLease, WebCoordinator] = WeakKeyDictionary()


def coordinator(settings: SettingsLease) -> WebCoordinator:
    found = _COORDINATORS.get(settings)
    if found is None:
        found = _COORDINATORS[settings] = WebCoordinator(settings)
    return found
