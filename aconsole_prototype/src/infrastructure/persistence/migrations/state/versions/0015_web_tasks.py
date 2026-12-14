"""State revision 0015: work in browser accounts.

``down_revision`` is ``0014``. ``web_tasks`` keeps the prepared text of a task.
The answer is a concept whose slug is the task id; ``web_results`` records for
each of its revisions where it came from. It has no reference to the task, so
the origin stays known after the task is deleted.
"""

from __future__ import annotations

from alembic import op

revision: str = "0015"
down_revision: str = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE web_tasks (
        task_id TEXT PRIMARY KEY,
        provider_id TEXT NOT NULL,
        mode_id TEXT NOT NULL,
        skill_id TEXT NOT NULL DEFAULT '',
        skill_version TEXT NOT NULL DEFAULT '',
        title TEXT NOT NULL,
        goal TEXT NOT NULL,
        prompt TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'draft' CHECK(state IN ('draft', 'sent', 'imported')),
        session_url TEXT NOT NULL DEFAULT '',
        updated_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""CREATE TABLE web_results (
        revision_id TEXT PRIMARY KEY
            REFERENCES concept_revisions(revision_id) ON DELETE CASCADE,
        task_id TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        mode_id TEXT NOT NULL,
        skill_id TEXT NOT NULL,
        skill_version TEXT NOT NULL,
        session_url TEXT NOT NULL,
        imported_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")


def downgrade() -> None:
    op.execute("DROP TABLE web_results")
    op.execute("DROP TABLE web_tasks")
