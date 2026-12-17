"""Process entry: run the daemon until SIGINT/SIGTERM and close in reverse.

The shutdown coordinator lives in ``shutdown_lifecycle`` so the composition
root can call it without importing this process entry eagerly. This module
keeps the environment mapping and the public ``serve_until_signal`` wrapper.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from bootstrap.app_config import AppConfig
from bootstrap.app_container import AppContainer
from bootstrap.browser_gateway import event_epoch
from bootstrap.data_dir_lock import DataDirLock, data_dir
from bootstrap.shutdown_lifecycle import (
    DEFAULT_SHUTDOWN_TIMEOUT,
    EXIT_OK,
    EXIT_SHUTDOWN_ERROR,
    EXIT_SHUTDOWN_TIMEOUT,
)
from bootstrap.shutdown_lifecycle import serve_until_signal as _serve_until_signal
from bootstrap.shutdown_protocol import DaemonHost

__all__ = [
    "DEFAULT_SHUTDOWN_TIMEOUT",
    "EXIT_OK",
    "EXIT_SHUTDOWN_ERROR",
    "EXIT_SHUTDOWN_TIMEOUT",
    "main",
    "serve_until_signal",
]


def main() -> int:
    """Build the process configuration and run one daemon event loop."""
    config = _config_from_env()
    if config is None or config.settings_path is None:
        print("aconsoled: set ACONSOLE_SETTINGS_DB to the settings database path", file=sys.stderr)
        return 2
    lock = DataDirLock.take(config.settings_path)
    if lock is None:
        print(f"aconsoled: the data folder {data_dir(config.settings_path)} is already used "
              + "by another AConsole daemon; stop it or set another ACONSOLE_SETTINGS_DB",
              file=sys.stderr)
        return 1
    with lock:
        return asyncio.run(_serve_process(config))


async def _serve_process(config: AppConfig) -> int:
    """A thread that outlived the shutdown deadline must not keep the process alive.

    Both ``asyncio.run`` and the interpreter would wait for it, so the process
    ends here. The closing of the late projects has already been reported.
    """
    code = await serve_until_signal(
        config, container=_boot_container(), shutdown_timeout=_shutdown_timeout_from_env())
    if code == EXIT_SHUTDOWN_TIMEOUT:
        _ = sys.stdout.flush()
        _ = sys.stderr.flush()
        os._exit(code)
    return code


async def serve_until_signal(
    config: AppConfig,
    *,
    container: DaemonHost | None = None,
    shutdown_timeout: float | None = None,
) -> int:
    """Start E0, wait for SIGINT/SIGTERM, and release E3 → E2 → E1 → E0."""
    return await _serve_until_signal(
        config,
        container=container,
        container_factory=_new_container,
        shutdown_timeout=shutdown_timeout,
    )


def _boot_container() -> DaemonHost:
    runtime = os.environ.get("ACONSOLE_RUNTIME_PROFILE")
    return _new_container(Path(runtime) if runtime else None)


def _new_container(runtime_profile: Path | None = None) -> DaemonHost:
    return AppContainer.boot(runtime_profile=runtime_profile)


def _config_from_env() -> AppConfig | None:
    settings_path = os.environ.get("ACONSOLE_SETTINGS_DB")
    if not settings_path:
        return None
    client_dir = os.environ.get("ACONSOLE_CLIENT_DIR")
    project_root = os.environ.get("ACONSOLE_PROJECT_ROOT")
    catalog_root = os.environ.get("ACONSOLE_CATALOG_ROOT")
    bundled_extensions = os.environ.get("ACONSOLE_BUNDLED_EXTENSIONS_DIR")
    return AppConfig(
        settings_path=Path(settings_path),
        host=os.environ.get("ACONSOLE_HOST", "127.0.0.1"),
        port=_port_from_env(),
        client_dir=None if client_dir is None else Path(client_dir),
        project_root=Path(project_root) if project_root else None,
        epoch=event_epoch(),
        local_agents=os.environ.get("ACONSOLE_LOCAL_AGENTS") == "1",
        catalog_url=os.environ.get("ACONSOLE_CATALOG_URL") or None,
        catalog_root=Path(catalog_root) if catalog_root else None,
        bundled_extensions_dir=Path(bundled_extensions) if bundled_extensions else None,
        max_open_projects=_max_open_projects_from_env(),
    )


def _port_from_env() -> int:
    raw = os.environ.get("ACONSOLE_PORT")
    return 0 if raw is None else int(raw)


def _max_open_projects_from_env() -> int | None:
    limit = int(os.environ.get("ACONSOLE_MAX_OPEN_PROJECTS") or 0)
    return limit if limit > 0 else None


def _shutdown_timeout_from_env() -> float:
    raw = os.environ.get("ACONSOLE_SHUTDOWN_TIMEOUT")
    return DEFAULT_SHUTDOWN_TIMEOUT if raw is None else float(raw)
