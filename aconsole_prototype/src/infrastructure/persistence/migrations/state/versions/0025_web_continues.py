"""State revision 0025: a web dialog may go on with a conversation of another site.

``web_tasks.continues`` names the dialog it took over. It is no foreign key: the
earlier dialog may be deleted, and the later one keeps its own messages.
"""

from alembic import op

revision: str = "0025"
down_revision: str = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE web_tasks ADD COLUMN continues TEXT NOT NULL DEFAULT ''")


def downgrade() -> None:
    op.execute("ALTER TABLE web_tasks DROP COLUMN continues")
