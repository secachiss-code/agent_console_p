"""Ports used by the S08 integration preview."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from application.use_cases.preview_integration_dto import IntegrationPreview, IntegrationSnapshot


class Principal(Protocol):
    """The authenticated caller, already narrowed to one active project."""

    @property
    def project_id(self) -> str:
        """The project that owns the previewed session."""
        ...


class PreviewSessionSource(Protocol):
    """A project-scoped session lookup."""

    def get(self, project_id: str, session_id: str) -> object | None:
        """Return the stored session for both ids, or ``None``."""
        ...


class IntegrationGit(Protocol):
    """A read-only Git boundary that captures exact commit snapshots."""

    async def capture(self, worktree: Path, target_ref: str) -> IntegrationSnapshot:
        """Resolve both commits and return their unified diff."""
        ...


class IntegrationPreviewStore(Protocol):
    """Durable storage for preview scope, OIDs, expiry, and diff bytes."""

    async def save(self, preview: IntegrationPreview, diff: str) -> None:
        """Persist the preview and its diff under ``preview.diff_ref``."""
        ...

    async def load(
        self,
        project_id: str,
        session_id: str,
        preview_id: str,
    ) -> IntegrationPreview | None:
        """Read one preview inside its project/session scope."""
        ...


class Clock(Protocol):
    """Wall-clock source used for the preview expiry."""

    def epoch_ms(self) -> int:
        """Current UTC time in epoch milliseconds."""
        ...


type ClockSource = Clock | Callable[[], int]
type PreviewIdFactory = Callable[[], str]


__all__ = [
    "Clock",
    "ClockSource",
    "IntegrationGit",
    "IntegrationPreviewStore",
    "PreviewIdFactory",
    "PreviewSessionSource",
    "Principal",
]
