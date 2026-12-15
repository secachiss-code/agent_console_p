"""Conversations that an agent of a session starts.

``origin_session`` names the session whose agent asked; empty for a person.
``hold`` keeps an agent's question from the site: ``approval`` while a person
decides, ``refused`` after a refusal.
"""

from alembic import op

revision: str = "0017"
down_revision: str = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE web_tasks ADD COLUMN origin_session TEXT NOT NULL DEFAULT ''")
    op.execute("""ALTER TABLE web_tasks ADD COLUMN hold TEXT NOT NULL DEFAULT ''
        CHECK(hold IN ('', 'approval', 'refused'))""")


def downgrade() -> None:
    op.execute("ALTER TABLE web_tasks DROP COLUMN hold")
    op.execute("ALTER TABLE web_tasks DROP COLUMN origin_session")
