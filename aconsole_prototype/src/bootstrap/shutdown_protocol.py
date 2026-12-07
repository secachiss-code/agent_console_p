"""Ports used by the daemon-wide reverse shutdown sequence.

Each echelon publishes one owner that can release its resources before an
absolute monotonic deadline. The owner stops accepting new work immediately;
when the deadline has already expired it cancels and reaps its own tasks
instead of waiting for them.
"""

from __future__ import annotations

from typing import Protocol

from bootstrap.app_config import AppConfig


class ShutdownOwner(Protocol):
    """One echelon that releases its resources before ``deadline``."""

    async def close_before(self, deadline: float) -> None: ...


class DaemonHost(Protocol):
    """The composition root surface consumed by the shutdown entry."""

    loaded_modules: tuple[str, ...]

    @property
    def shutdown_owners(self) -> tuple[ShutdownOwner | None, ...]: ...

    async def start_e0(self, config: AppConfig) -> object: ...

    async def stop_accepting(self) -> None: ...


__all__ = ["DaemonHost", "ShutdownOwner"]
