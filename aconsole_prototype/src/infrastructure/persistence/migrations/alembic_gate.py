"""Serialize migration environments across settings and project databases."""

from __future__ import annotations

from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alembic.config import Config

_gate = Lock()


def serialized_alembic() -> Lock:
    return _gate


def require_revisions(config: Config) -> None:
    from alembic.script import ScriptDirectory

    if not ScriptDirectory.from_config(config).get_heads():
        raise RuntimeError("Database migration revisions are missing from the distribution")
