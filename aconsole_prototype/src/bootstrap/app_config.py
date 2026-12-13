"""Deployment-owned inputs of the E0 composition entry.

Only the loopback listener and the settings contour are opened at start.
Project, agent, and diagnostic echelons are activated by their own cards.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

type ReadPassword = Callable[[str, str], str | None]

LOOPBACK_ORIGINS: frozenset[str] = frozenset(
    ("http://127.0.0.1", "http://localhost"),
)
_LOOPBACK_HOSTS = frozenset(("127.0.0.1", "::1", "localhost"))


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Inputs needed to open E0 without selecting a project."""

    settings_path: Path | None = None
    host: str = "127.0.0.1"
    port: int = 0
    allowed_origins: frozenset[str] = LOOPBACK_ORIGINS
    read_password: ReadPassword | None = None
    epoch: str = "e0"
    client_dir: Path | None = None
    project_root: Path | None = None
    local_agents: bool = False
    catalog_url: str | None = None
    catalog_root: Path | None = None
    """The ``root.json`` that the extension catalog is trusted by."""
    bundled_extensions_dir: Path | None = None
    max_open_projects: int | None = None
    """``None``: half of the available CPUs, from two to eight."""

    def __post_init__(self) -> None:
        if self.host not in _LOOPBACK_HOSTS:
            raise ValueError("E0 listener must bind a loopback host")
        if not 0 <= self.port <= 65535:
            raise ValueError("E0 listener port is outside 0..65535")
        if not self.allowed_origins:
            raise ValueError("E0 requires at least one allowed Origin")
        if self.epoch == "":
            raise ValueError("E0 epoch must not be empty")

    @classmethod
    def for_settings(
        cls,
        path: Path,
        *,
        read_password: ReadPassword | None = None,
        client_dir: Path | None = None,
    ) -> AppConfig:
        """Build the default loopback configuration for one settings file."""
        return cls(
            settings_path=path,
            read_password=read_password,
            client_dir=client_dir,
        )
