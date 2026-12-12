"""State revision 0011: keep the chosen agent profile next to its session.

``down_revision`` is ``0010``. The profile used to live only in the settings
database, so a session and its profile could not be saved in one transaction.
``NULL`` marks a session written before this revision; its profile is still
read from settings until the next launch stores it here.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("work_sessions", sa.Column("profile_id", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("work_sessions", "profile_id")
