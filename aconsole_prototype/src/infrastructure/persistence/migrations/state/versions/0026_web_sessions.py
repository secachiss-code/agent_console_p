"""State revision 0026: every web dialog belongs to a work session.

A dialog of an agent goes to the session of that agent. A dialog of a person gets
a Web session of its own when the project opens: the migration does not know the
project. It is no foreign key: a concept keeps its dialogs outside of sessions.
"""

from alembic import op

revision: str = "0026"
down_revision: str = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE web_tasks ADD COLUMN session_id TEXT NOT NULL DEFAULT ''")
    op.execute("""UPDATE web_tasks SET session_id = origin_session
        WHERE origin_session NOT LIKE 'concept:%'""")
    op.execute("CREATE INDEX idx_web_tasks_session ON web_tasks(session_id)")


def downgrade() -> None:
    op.execute("DROP INDEX idx_web_tasks_session")
    op.execute("ALTER TABLE web_tasks DROP COLUMN session_id")
