"""Serve until a stop signal and release daemon resources in reverse order.

The signal only sets one event; a repeated signal never starts a second
cleanup. Before any close hook runs, E0 drops readiness and the listener stops
admitting new connections. E3, E2, E1, and E0 then receive the same absolute
monotonic deadline. A failing stage is recorded, but every later owner still
runs. A stage still running at the deadline is cancelled and the rest share a
one-second window after it (``bounded_stages``); nothing waits longer. Partial
startup passes only the owners that were actually created, and a rollback that
overruns its window also ends with 124.

A timeout is reported separately from an ordinary cleanup failure with exit
code 124; other shutdown errors return 1. Both keep the diagnostic exception
text on stderr. Signal handlers are removed in ``finally``.
"""

from __future__ import annotations

import asyncio
import signal
import sys
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from bootstrap.app_config import AppConfig
from bootstrap.bounded_stages import Stage, run_stages
from bootstrap.e0_start_support import report_started
from bootstrap.rollback_timeout import RollbackTimeout
from bootstrap.shutdown_protocol import DaemonHost

DEFAULT_SHUTDOWN_TIMEOUT = 10.0
EXIT_OK = 0
EXIT_SHUTDOWN_ERROR = 1
EXIT_SHUTDOWN_TIMEOUT = 124

type _Factory = Callable[[], DaemonHost]


async def serve_until_signal(
    config: AppConfig,
    *,
    container: DaemonHost | None = None,
    container_factory: _Factory | None = None,
    shutdown_timeout: float | None = None,
) -> int:
    """Start E0, wait for a stop signal, and close E3 → E2 → E1 → E0."""
    timeout = DEFAULT_SHUTDOWN_TIMEOUT if shutdown_timeout is None else shutdown_timeout
    if timeout <= 0:
        raise ValueError("shutdown timeout must be positive")
    app = _container(container, container_factory)
    stop = asyncio.Event()
    handlers = _install_signal_handlers(stop)
    started = False
    try:
        try:
            _ = await app.start_e0(config)
            started = True
        except Exception as error:
            _report_failure("startup", error)
            if await _close_partial(app, timeout) or isinstance(error, RollbackTimeout):
                return EXIT_SHUTDOWN_TIMEOUT
            return EXIT_SHUTDOWN_ERROR
        report_started(app)
        if not stop.is_set():
            _ = await stop.wait()
        deadline = asyncio.get_running_loop().time() + timeout
        try:
            await _shutdown(app, deadline)
        except ExceptionGroup as error:
            _report_failure("shutdown", error)
            if _has_timeout(error):
                return EXIT_SHUTDOWN_TIMEOUT
            return EXIT_SHUTDOWN_ERROR
        return EXIT_OK
    except asyncio.CancelledError:
        if started:
            try:
                await _shutdown(app, asyncio.get_running_loop().time() + timeout)
            except ExceptionGroup:
                pass
        raise
    finally:
        _remove_signal_handlers(handlers)


def _container(container: DaemonHost | None, factory: _Factory | None) -> DaemonHost:
    if container is not None:
        return container
    if factory is not None:
        return factory()
    raise ValueError("serve_until_signal requires a container or a container factory")


async def _shutdown(app: DaemonHost, deadline: float) -> None:
    """Run the readiness stage and every owner, collecting all failures.

    No stage is awaited past ``deadline + GRACE_S``: a stage still running
    then is named in a ``TimeoutError`` and left behind for the process exit.
    """
    stages: list[Stage] = [("stop accepting", app.stop_accepting)]
    stages += [(f"{type(owner).__name__}.close_before", partial(owner.close_before, deadline))
               for owner in app.shutdown_owners if owner is not None]
    report = await run_stages(stages, deadline)
    errors = list(report.errors)
    if report.unfinished:
        errors.append(TimeoutError("still running after the shutdown deadline: "
                                   + ", ".join(report.unfinished)))
    if errors:
        raise ExceptionGroup("daemon shutdown", errors)


async def _close_partial(app: DaemonHost, timeout: float) -> bool:
    """Close only the owners already created by a failed startup; true on timeout."""
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        await _shutdown(app, deadline)
    except ExceptionGroup as error:
        _report_failure("partial shutdown", error)
        return _has_timeout(error)
    return False


def _install_signal_handlers(stop: asyncio.Event) -> _Handlers:
    loop = asyncio.get_running_loop()
    installed: list[signal.Signals] = []
    try:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, stop.set)
            installed.append(signum)
    except BaseException:
        _remove_signal_handlers(_Handlers(loop, installed))
        raise
    return _Handlers(loop, installed)


def _remove_signal_handlers(handlers: _Handlers) -> None:
    for signum in handlers.installed:
        _ = handlers.loop.remove_signal_handler(signum)


def _has_timeout(error: Exception) -> bool:
    if isinstance(error, TimeoutError):
        return True
    if isinstance(error, ExceptionGroup):
        return any(_has_timeout(child) for child in error.exceptions)
    return False


def _report_failure(stage: str, error: BaseException) -> None:
    print(f"aconsoled {stage} failed: {type(error).__name__}: {error}", file=sys.stderr)
    if isinstance(error, ExceptionGroup):
        for child in error.exceptions:
            print(f"aconsoled {stage}: {child}", file=sys.stderr)
    traceback.print_exception(error, file=sys.stderr)


@dataclass(frozen=True, slots=True)
class _Handlers:
    loop: asyncio.AbstractEventLoop
    installed: list[signal.Signals]


__all__ = [
    "DEFAULT_SHUTDOWN_TIMEOUT",
    "EXIT_OK",
    "EXIT_SHUTDOWN_ERROR",
    "EXIT_SHUTDOWN_TIMEOUT",
    "serve_until_signal",
]
