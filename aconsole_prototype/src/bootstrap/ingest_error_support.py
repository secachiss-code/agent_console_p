"""Reduce Ingest start failures to safe, stable diagnostics."""

from __future__ import annotations

import errno
from collections.abc import Mapping

from bootstrap.ingest_dto import (
    IngestReadinessTimeout,
    IngestStoppedBeforeReady,
    SafeError,
)
from core.errors.aconsole_error import AconsoleError


def safe_error(exc: BaseException | SafeError | str) -> SafeError:
    """Return a stable code and a message with no raw failure details."""
    if isinstance(exc, SafeError):
        return exc
    if isinstance(exc, str):
        return SafeError("ingest_unavailable", exc)
    if isinstance(exc, IngestStoppedBeforeReady):
        cause = exc.__cause__
        details: Mapping[str, object] = {} if cause is None else {"cause": type(cause).__name__}
        return SafeError(
            "ingest_stopped_before_ready",
            "Ingest consumer stopped before it confirmed readiness",
            details,
        )
    if isinstance(exc, IngestReadinessTimeout | TimeoutError):
        return SafeError(
            "ingest_readiness_timeout",
            "Ingest did not confirm readiness before the deadline",
        )
    if isinstance(exc, OSError):
        if exc.errno == errno.EADDRINUSE:
            return SafeError(
                "ingest_port_in_use",
                "Ingest loopback port is already in use",
                {"errno": exc.errno},
            )
        return SafeError(
            "ingest_bind_failed",
            "Ingest loopback listener could not bind",
            {"errno": exc.errno},
        )
    if isinstance(exc, AconsoleError):
        return SafeError(
            f"ingest_{exc.code.name.casefold()}",
            exc.message,
            dict(exc.details),
        )
    return SafeError(
        "ingest_start_failed",
        "Ingest failed to start",
        {"type": type(exc).__name__},
    )


__all__ = ["safe_error"]
