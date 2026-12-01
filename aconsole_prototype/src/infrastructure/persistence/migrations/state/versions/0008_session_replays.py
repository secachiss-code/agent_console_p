"""State revision 0008: durable replay rows for idempotent commands.

``down_revision`` is ``0007``. ``operation_replays`` keeps one canonical
request digest and its committed outcome per ``(operation, scope_key,
request_id)``. H23 uses it to return the same session id for a repeated
create request and to reject a different payload under the same request id.
The scope key is a canonical JSON tuple, so a project or actor id cannot
collide through a separator.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    _ = op.create_table(
        "operation_replays",
        sa.Column("operation", sa.Text(), primary_key=True),
        sa.Column("scope_key", sa.Text(), primary_key=True),
        sa.Column("request_id", sa.Text(), primary_key=True),
        sa.Column("request_digest", sa.Text(), nullable=False),
        sa.Column("outcome_json", sa.Text(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )


def downgrade() -> None:
    op.drop_table("operation_replays")
