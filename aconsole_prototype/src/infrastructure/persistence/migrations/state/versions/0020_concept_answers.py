"""State revision 0020: answers of a web model are worked on once, proposals know their base.

``concept_jobs`` is written with the answer in one transaction; the work on it
is picked up after a restart. ``concept_calls`` now names its answer, its place
in it and the revision it was proposed for; ``reported_to`` is the question that
carries its result back to the model. ``decided`` keeps the decision of a person
so a repeat returns it. ``concept_revisions.title`` keeps the title of each new
revision; older ones have none and none is invented for them.

Old pending proposals have no known base: they become ``stale`` and are asked
again on top of the current revision.
"""

from alembic import op

revision: str = "0020"
down_revision: str = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE concept_revisions ADD COLUMN title TEXT")
    op.execute("""CREATE TABLE concept_jobs (
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        answer_id TEXT NOT NULL,
        slug TEXT NOT NULL REFERENCES concept_documents(slug) ON DELETE CASCADE,
        question_id TEXT NOT NULL,
        base_revision INTEGER NOT NULL,
        stage TEXT NOT NULL DEFAULT 'new' CHECK(stage IN ('new', 'done')),
        created_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (task_id, answer_id)
    ) STRICT""")
    op.execute("CREATE INDEX concept_jobs_stage ON concept_jobs(stage, task_id)")
    op.execute("""CREATE TABLE concept_calls_new (
        call_id TEXT PRIMARY KEY,
        slug TEXT NOT NULL REFERENCES concept_documents(slug) ON DELETE CASCADE,
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        answer_id TEXT NOT NULL DEFAULT '',
        ordinal INTEGER NOT NULL DEFAULT 0,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending', 'applied', 'rejected', 'done', 'failed',
                                            'conflict', 'stale')),
        result TEXT NOT NULL DEFAULT '',
        result_kind TEXT NOT NULL DEFAULT '' CHECK(result_kind IN ('', 'file')),
        base_revision INTEGER NOT NULL DEFAULT 0,
        reported_to TEXT NOT NULL DEFAULT '',
        decided TEXT NOT NULL DEFAULT '' CHECK(decided IN ('', 'apply', 'reject')),
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""INSERT INTO concept_calls_new (call_id, slug, task_id, tool, args_json, state,
        result, reported_to, created_at_epoch_ms)
        SELECT call_id, slug, task_id, tool, args_json,
            CASE WHEN state = 'pending' THEN 'stale' ELSE state END,
            CASE WHEN state = 'pending'
                THEN 'База этого предложения неизвестна: запросите его заново.' ELSE result END,
            CASE WHEN reported = 1 OR state = 'pending' THEN 'legacy' ELSE '' END,
            created_at_epoch_ms
        FROM concept_calls""")
    op.execute("DROP TABLE concept_calls")
    op.execute("ALTER TABLE concept_calls_new RENAME TO concept_calls")
    op.execute("CREATE INDEX concept_calls_task ON concept_calls(task_id, state)")
    op.execute("CREATE INDEX concept_calls_report ON concept_calls(task_id, reported_to)")


def downgrade() -> None:
    op.execute("DROP TABLE concept_jobs")
    op.execute("ALTER TABLE concept_revisions DROP COLUMN title")
