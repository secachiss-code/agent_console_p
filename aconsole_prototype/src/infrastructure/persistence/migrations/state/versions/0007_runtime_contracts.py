"""State revision 0007: optimistic-lock version and restart boot id.

``down_revision`` is ``0006``. ``plan_nodes.version`` starts at zero for every
existing row and only grows through a conditional update in D19. The CHECK
keeps a negative version out of the table. ``plan_nodes.lease_boot_id`` is
NULL for rows written before a daemon boot and records the boot that owns a
live lease. Both columns are added without rewriting the stored rows, so the
D17/D18/D22 readers keep working during the upgrade.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | None = None
depends_on: str | None = None

_UPGRADE: tuple[str, ...] = (
    "ALTER TABLE plan_nodes ADD COLUMN version INTEGER NOT NULL DEFAULT 0 CHECK(version >= 0)",
    "ALTER TABLE plan_nodes ADD COLUMN lease_boot_id TEXT",
)

_DOWNGRADE: tuple[str, ...] = (
    "ALTER TABLE plan_nodes DROP COLUMN lease_boot_id",
    "ALTER TABLE plan_nodes DROP COLUMN version",
)


@contextmanager
def _ddl_batch() -> Generator[None]:
    op.execute("SAVEPOINT aconsole_runtime_0007")
    try:
        yield
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_runtime_0007")
        raise
    else:
        op.execute("RELEASE SAVEPOINT aconsole_runtime_0007")


def upgrade() -> None:
    with _ddl_batch():
        for statement in _UPGRADE:
            op.execute(statement)


def downgrade() -> None:
    with _ddl_batch():
        for statement in _DOWNGRADE:
            op.execute(statement)
