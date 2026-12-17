"""Composition root: start E0 once, in order, or release what was created.

Settings are opened and migrated first on the owning thread. Only then does
the loopback listener bind. Readiness is published after both steps succeed,
so a failed bind closes the settings connection and leaves no half-open E0.
E1, E2, and E3 are deliberately absent from this entry; their own cards open
them when a project or a feature is requested.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from bootstrap.app_config import AppConfig
from bootstrap.e0_runtime import E0Runtime
from bootstrap.e0_start_support import (
    attach_state,
    coerce_config,
    coerce_gateway,
    open_settings,
    roll_back_start,
    start_gateway,
)
from bootstrap.gateway_port_protocol import GatewayPort, LoopbackEndpoint
from bootstrap.settings_lease import SettingsConnection
from bootstrap.shutdown_protocol import ShutdownOwner
from bootstrap.wire_core import wire_core
from presentation.transport.ws_gateway import WsGateway

if TYPE_CHECKING:
    from bootstrap.browser_home import BrowserHome
    from infrastructure.runtime.execution_services import ExecutionServices

_ABORT_S = 5.0


@dataclass(slots=True)
class AppContainer:
    loaded_modules: tuple[str, ...]
    execution: ExecutionServices | None = None
    e3: ShutdownOwner | None = None
    e2: ShutdownOwner | None = None
    e1: ShutdownOwner | None = None
    _runtime: E0Runtime | None = field(default=None, init=False, repr=False, compare=False)
    _home: BrowserHome | None = field(default=None, init=False, repr=False, compare=False)

    @staticmethod
    def boot(*, runtime_profile: Path | None = None) -> AppContainer:
        modules = wire_core()
        if runtime_profile is None:
            return AppContainer(loaded_modules=modules)

        from infrastructure.runtime.execution_services import ExecutionServices
        from infrastructure.runtime.runtime_profile import load_runtime

        return AppContainer(
            loaded_modules=modules,
            execution=ExecutionServices(load_runtime(runtime_profile)),
        )

    @property
    def runtime(self) -> E0Runtime | None:
        return self._runtime

    async def start_e0(
        self,
        config: AppConfig | Path | AbstractContextManager[SettingsConnection],
        gateway: GatewayPort | WsGateway | None = None,
    ) -> E0Runtime:
        """Open settings, bind loopback, and only then publish E0 ready."""
        current = self._runtime
        if current is not None and not current.closed:
            return current

        app_config = coerce_config(config)
        modules = self.loaded_modules if self.loaded_modules else wire_core()
        settings = open_settings(config, app_config)
        transport: GatewayPort | None = None
        project_open = None
        home: BrowserHome | None = None
        try:
            if gateway is None and (
                app_config.client_dir is not None or app_config.project_root is not None
            ):
                from bootstrap.browser_home import BrowserHome

                home = BrowserHome(app_config, settings, self.execution)
                self.e1 = self._home = home
                gateway = home.gateway
                project_open = home.is_open
                await home.open_initial()
            transport = coerce_gateway(gateway, app_config)
            endpoint = await start_gateway(transport, app_config)
            runtime = E0Runtime(
                loaded_modules=modules,
                endpoint=endpoint,
                settings=settings,
                gateway=transport,
                config=app_config,
                project_open=project_open,
            )
            attach_state(transport, runtime)
        except BaseException as error:
            self.e1 = self._home = None
            await roll_back_start(home, transport, settings, error, _ABORT_S)
            raise
        self._runtime = runtime
        return runtime

    @property
    def shutdown_owners(self) -> tuple[ShutdownOwner | None, ...]:
        """The live echelons in the order the daemon releases them."""
        return (self.e3, self.e2, self.e1, self._runtime)

    async def stop_accepting(self) -> None:
        """Drop readiness and refuse new work before the first await.

        Readiness falls and the browser services switch to stopping in this
        step of the loop, so a command that arrives on an already accepted
        WebSocket while the listener closes gets ``SERVER_BUSY``.
        """
        if self._home is not None:
            self._home.stop_accepting()
        runtime = self._runtime
        if runtime is not None:
            await runtime.stop_accepting()

    async def serve_until_signal(
        self,
        config: AppConfig | None = None,
        *,
        shutdown_timeout: float | None = None,
    ) -> int:
        """Start E0 and serve until SIGINT/SIGTERM, then close in reverse."""
        from bootstrap.shutdown_lifecycle import serve_until_signal

        return await serve_until_signal(
            AppConfig() if config is None else config,
            container=self,
            shutdown_timeout=shutdown_timeout,
        )

    async def aclose(self) -> None:
        """Release the current E0 runtime. A repeat is a no-op."""
        runtime = self._runtime
        self._runtime = None
        owners = (self.e3, self.e2, self.e1, runtime)
        self.e1 = self.e2 = self.e3 = None
        if runtime is None or runtime.closed:
            return
        await runtime.stop_accepting()
        errors: list[Exception] = []
        for owner in owners:
            if owner is None:
                continue
            try:
                await owner.close_before(float("inf"))
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("daemon shutdown", errors)

    async def __aenter__(self) -> AppContainer:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    @classmethod
    def settings(cls, path: Path) -> AbstractContextManager[SettingsConnection]:
        """Legacy per-call settings entry, kept for existing daemon users."""
        from infrastructure.persistence.migrations.settings import migrated_settings

        return migrated_settings(path)


__all__ = [
    "AppConfig",
    "AppContainer",
    "E0Runtime",
    "GatewayPort",
    "LoopbackEndpoint",
]
