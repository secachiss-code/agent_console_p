"""Apply ``settings.db`` revisions on the SQLCipher connection from D02.

``upgrade(path, key)`` moves an empty or older file to the current head.
``upgrade(path, key, "0001")`` stops at the registry tables. A second call
leaves rows already stored in the file. The key is applied by
``open_settings_connection`` and is not copied into Alembic options.
Revision ``0001`` belongs to this settings chain, not to ``state``.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Generator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

from infrastructure.persistence.migrations.alembic_gate import require_revisions, serialized_alembic
from infrastructure.persistence.settings_key import ReadPassword, load_settings_key

if TYPE_CHECKING:
    from alembic.config import Config

_SCRIPT_LOCATION = Path(__file__).resolve().parent


def upgrade(db_path: Path, key: str, revision: str = "head") -> None:
    """Upgrade ``db_path`` to ``revision`` (default: the current head)."""
    # Alembic belongs to E2. Load it only when a migration runs.
    from alembic import command

    from infrastructure.persistence.settings_connection import open_settings_connection

    target = db_path.resolve()

    with serialized_alembic():
        config = _config()
        require_revisions(config)
        config.attributes["connection_factory"] = lambda: open_settings_connection(target, key)
        command.upgrade(config, revision)


@contextmanager
def migrated_settings(
    path: Path, *, read_password: ReadPassword | None = None,
) -> Generator[sqlite3.Connection]:
    from infrastructure.persistence.settings_connection import open_settings_connection

    key = load_settings_key(read_password)
    upgrade(path, key)
    with closing(open_settings_connection(path, key)) as connection:
        yield connection


def _config() -> Config:
    from alembic.config import Config

    config = Config()
    config.set_main_option("script_location", str(_SCRIPT_LOCATION))
    return config

