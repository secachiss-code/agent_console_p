"""State revision 0009: optimistic draft revision for the H24 plan save.

``down_revision`` is ``0008``. ``plan_topologies.draft_revision`` starts at
zero for every stored plan and only grows through the conditional save in H24.
The CHECK keeps a negative revision out of the table. The column is added
without rewriting existing rows, so the D17/D18/D19/D22 readers keep working
during the upgrade.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | None = None
depends_on: str | None = None

_UPGRADE: tuple[str, ...] = (
    (
        "ALTER TABLE plan_topologies ADD COLUMN draft_revision INTEGER NOT NULL "
        "DEFAULT 0 CHECK(draft_revision >= 0)"
    ),
)

_DOWNGRADE: tuple[str, ...] = ("ALTER TABLE plan_topologies DROP COLUMN draft_revision",)


@contextmanager
def _ddl_batch() -> Generator[None]:
    op.execute("SAVEPOINT aconsole_plan_draft_0009")
    try:
        yield
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_plan_draft_0009")
        raise
    else:
        op.execute("RELEASE SAVEPOINT aconsole_plan_draft_0009")


def upgrade() -> None:
    with _ddl_batch():
        for statement in _UPGRADE:
            op.execute(statement)


def downgrade() -> None:
    with _ddl_batch():
        for statement in _DOWNGRADE:
            op.execute(statement)
