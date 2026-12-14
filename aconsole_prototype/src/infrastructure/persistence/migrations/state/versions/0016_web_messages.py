"""Questions and answers of a conversation with a browser account."""

from alembic import op

revision: str = "0016"
down_revision: str = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE web_messages (
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        message_id TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('question', 'answer')),
        text TEXT NOT NULL,
        sources_json TEXT NOT NULL DEFAULT '[]',
        created_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (task_id, message_id)
    ) STRICT""")
    # Until now the answers of a task were kept as revisions of a concept only.
    op.execute("""INSERT INTO web_messages
        SELECT task_id, 'question', 'question', goal, '[]', COALESCE(
            (SELECT MIN(imported_at_epoch_ms) - 1 FROM web_results r WHERE r.task_id = t.task_id),
            updated_at_epoch_ms)
        FROM web_tasks t""")
    op.execute("""INSERT INTO web_messages
        SELECT r.task_id, r.revision_id, 'answer', c.markdown_content, c.sources_json,
            r.imported_at_epoch_ms
        FROM web_results r JOIN web_tasks USING (task_id)
        JOIN concept_revisions c USING (revision_id)
        ORDER BY c.revision_num""")


def downgrade() -> None:
    op.execute("DROP TABLE web_messages")
