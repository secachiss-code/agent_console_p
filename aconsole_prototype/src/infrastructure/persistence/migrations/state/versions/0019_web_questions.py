"""State revision 0019: every question of a web dialog has its own state.

``web_questions`` queues the questions of a dialog by ``seq``; only the head may
be prepared and sent. ``approval`` says what lets a question of an agent go:
``free`` (no approval asked), ``run`` (until its CLI run ends) or ``person``.
The key is ``(task_id, question_id)`` with the id of the question in
``web_messages``: revision 0016 gave every first question the id ``question``,
and stored ids are kept. ``web_attempts`` records each try of the
browser extension; ``granted_at_epoch_ms`` is the one right to click send.
An answer names its question in ``web_messages.question_id``.

Old dialogs are carried over without guessing: an answer is bound to a question
only when it follows it directly, and the last question whose fate is not known
waits for a person.
"""

from alembic import op

revision: str = "0019"
down_revision: str = "0018"
branch_labels = None
depends_on = None

_STATES = ("'approval', 'queued', 'preparing', 'needs_user', 'submitting', 'sent', "
           + "'uncertain', 'answered', 'cancelled'")


def upgrade() -> None:
    op.execute(f"""CREATE TABLE web_questions (
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        question_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        turn TEXT NOT NULL CHECK(turn IN ('human', 'agent', 'tool_results')),
        state TEXT NOT NULL CHECK(state IN ({_STATES})),
        reason TEXT NOT NULL DEFAULT '',
        prompt TEXT NOT NULL,
        attempt_id TEXT NOT NULL DEFAULT '',
        granted INTEGER NOT NULL DEFAULT 0 CHECK(granted IN (0, 1)),
        answer_id TEXT NOT NULL DEFAULT '',
        base_revision INTEGER NOT NULL DEFAULT 0,
        request_owner TEXT NOT NULL DEFAULT '',
        request_id TEXT NOT NULL DEFAULT '',
        request_digest TEXT NOT NULL DEFAULT '',
        resolution TEXT NOT NULL DEFAULT '',
        approval TEXT NOT NULL DEFAULT '' CHECK(approval IN ('', 'free', 'run', 'person')),
        created_at_epoch_ms INTEGER NOT NULL,
        updated_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (task_id, question_id),
        UNIQUE (task_id, seq)
    ) STRICT""")
    op.execute("""CREATE UNIQUE INDEX web_questions_request
        ON web_questions(request_owner, request_id) WHERE request_id != ''""")
    op.execute("CREATE INDEX web_questions_queue ON web_questions(task_id, state, seq)")
    op.execute("CREATE INDEX web_questions_state ON web_questions(state, updated_at_epoch_ms)")
    op.execute("""CREATE TABLE web_attempts (
        attempt_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL,
        question_id TEXT NOT NULL,
        instance TEXT NOT NULL,
        lease_until_epoch_ms INTEGER NOT NULL,
        prompt_digest TEXT NOT NULL,
        granted_at_epoch_ms INTEGER NOT NULL DEFAULT 0,
        outcome TEXT NOT NULL DEFAULT '',
        created_at_epoch_ms INTEGER NOT NULL,
        FOREIGN KEY (task_id, question_id)
            REFERENCES web_questions(task_id, question_id) ON DELETE CASCADE
    ) STRICT""")
    op.execute("CREATE INDEX web_attempts_question ON web_attempts(task_id, question_id)")
    op.execute("ALTER TABLE web_messages ADD COLUMN question_id TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE web_messages ADD COLUMN attempt_id TEXT NOT NULL DEFAULT ''")
    op.execute("""ALTER TABLE web_tasks ADD COLUMN closed INTEGER NOT NULL DEFAULT 0
        CHECK(closed IN (0, 1))""")
    op.execute("ALTER TABLE web_tasks ADD COLUMN run_owner TEXT NOT NULL DEFAULT ''")
    op.execute("ALTER TABLE web_tasks ADD COLUMN auto_steps INTEGER NOT NULL DEFAULT 0")
    _carry_over()


def _carry_over() -> None:
    op.execute("""UPDATE web_messages SET question_id = COALESCE((
        SELECT o.previous FROM (SELECT task_id, message_id, role,
            LAG(role) OVER (PARTITION BY task_id ORDER BY created_at_epoch_ms, rowid) AS before,
            LAG(message_id) OVER (
                PARTITION BY task_id ORDER BY created_at_epoch_ms, rowid) AS previous
            FROM web_messages) AS o
        WHERE o.task_id = web_messages.task_id AND o.message_id = web_messages.message_id
            AND o.before = 'question'), '')
        WHERE role = 'answer'""")
    op.execute("""INSERT INTO web_questions (task_id, question_id, seq, turn, state, reason,
        prompt, answer_id, created_at_epoch_ms, updated_at_epoch_ms)
        SELECT q.task_id, q.message_id, q.seq,
            CASE WHEN t.origin_session = '' THEN 'human'
                WHEN t.origin_session LIKE 'concept:%' THEN CASE
                    WHEN q.text LIKE 'Результаты инструментов AConsole%' THEN 'tool_results'
                    ELSE 'human' END
                ELSE 'agent' END,
            CASE WHEN a.message_id IS NOT NULL THEN 'answered'
                WHEN q.seq < q.total THEN 'cancelled'
                WHEN t.hold = 'approval' THEN 'approval'
                WHEN t.hold = 'refused' THEN 'cancelled'
                WHEN t.state = 'draft' THEN 'needs_user'
                ELSE 'uncertain' END,
            CASE WHEN a.message_id IS NOT NULL THEN ''
                WHEN q.seq < q.total THEN 'migrated_unanswered'
                WHEN t.hold = 'refused' THEN 'refused'
                WHEN t.hold = 'approval' THEN ''
                ELSE 'migrated' END,
            CASE WHEN q.seq = q.total THEN t.prompt ELSE q.text END,
            COALESCE(a.message_id, ''), q.created_at_epoch_ms, t.updated_at_epoch_ms
        FROM (SELECT task_id, message_id, text, created_at_epoch_ms,
                ROW_NUMBER() OVER (PARTITION BY task_id ORDER BY created_at_epoch_ms, rowid) AS seq,
                COUNT(*) OVER (PARTITION BY task_id) AS total
              FROM web_messages WHERE role = 'question') AS q
        JOIN web_tasks t USING (task_id)
        LEFT JOIN web_messages a ON a.task_id = q.task_id AND a.role = 'answer'
            AND a.question_id = q.message_id""")


def downgrade() -> None:
    op.execute("ALTER TABLE web_tasks DROP COLUMN auto_steps")
    op.execute("ALTER TABLE web_tasks DROP COLUMN run_owner")
    op.execute("ALTER TABLE web_tasks DROP COLUMN closed")
    op.execute("ALTER TABLE web_messages DROP COLUMN attempt_id")
    op.execute("ALTER TABLE web_messages DROP COLUMN question_id")
    op.execute("DROP TABLE web_attempts")
    op.execute("DROP TABLE web_questions")
