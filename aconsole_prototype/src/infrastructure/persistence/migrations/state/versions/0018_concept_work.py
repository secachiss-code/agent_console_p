"""Work of a web model on a concept.

A dialog about a concept is a web task with ``origin_session`` ``concept:<slug>``.
``concept_options`` keeps whether the model may read project files.
``concept_calls`` keeps the tool calls found in its answers: reads run at once,
changes wait for a person.
"""

from alembic import op

revision: str = "0018"
down_revision: str = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE concept_options (
        slug TEXT PRIMARY KEY REFERENCES concept_documents(slug) ON DELETE CASCADE,
        files_allowed INTEGER NOT NULL DEFAULT 0 CHECK(files_allowed IN (0, 1))
    ) STRICT""")
    op.execute("""CREATE TABLE concept_calls (
        call_id TEXT PRIMARY KEY,
        slug TEXT NOT NULL REFERENCES concept_documents(slug) ON DELETE CASCADE,
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending', 'applied', 'rejected', 'done', 'failed')),
        result TEXT NOT NULL DEFAULT '',
        reported INTEGER NOT NULL DEFAULT 0 CHECK(reported IN (0, 1)),
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("CREATE INDEX concept_calls_task ON concept_calls(task_id, reported)")


def downgrade() -> None:
    op.execute("DROP TABLE concept_calls")
    op.execute("DROP TABLE concept_options")
