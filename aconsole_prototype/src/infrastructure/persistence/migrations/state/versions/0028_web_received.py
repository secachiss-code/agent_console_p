"""State revision 0028: files that a site made as a part of an answer."""

from alembic import op

revision: str = "0028"
down_revision: str = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE web_received (
        file_id TEXT PRIMARY KEY REFERENCES web_files(file_id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        question_id TEXT NOT NULL,
        FOREIGN KEY (task_id, question_id)
            REFERENCES web_questions(task_id, question_id) ON DELETE CASCADE
    ) STRICT""")
    op.execute("CREATE INDEX web_received_question ON web_received(task_id, question_id)")


def downgrade() -> None:
    op.execute("DROP TABLE web_received")
