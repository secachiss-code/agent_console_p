"""State revision 0027: files, tools and estimated tokens of web dialogs.

``base_revision`` of a question in a person's dialog now holds the time up to
which its site has been told the conversation, as it holds the revision of the
document in a dialog of a concept. ``frame`` names the skills and tools the site
knows. ``worked`` is 0 while the tools of the answer still have to run.
Token counts are estimates made from the texts; 0 means not estimated yet.
"""

from alembic import op

revision: str = "0027"
down_revision: str = "0026"
branch_labels = None
depends_on = None

_COLUMNS = (
    "frame TEXT NOT NULL DEFAULT ''",
    "worked INTEGER NOT NULL DEFAULT 1 CHECK(worked IN (0, 1))",
    "parts_json TEXT NOT NULL DEFAULT ''",
    "sent_tokens INTEGER NOT NULL DEFAULT 0",
    "answer_tokens INTEGER NOT NULL DEFAULT 0",
)


def upgrade() -> None:
    for column in _COLUMNS:
        op.execute(f"ALTER TABLE web_questions ADD COLUMN {column}")
    op.execute("""CREATE TABLE web_options (
        session_id TEXT PRIMARY KEY,
        tools INTEGER NOT NULL DEFAULT 1 CHECK(tools IN (0, 1)),
        skills_json TEXT NOT NULL DEFAULT '[]'
    ) STRICT""")
    op.execute("""CREATE TABLE web_files (
        file_id TEXT PRIMARY KEY,
        session_id TEXT NOT NULL,
        name TEXT NOT NULL,
        mime TEXT NOT NULL,
        size INTEGER NOT NULL,
        data BLOB NOT NULL,
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""CREATE TABLE web_question_files (
        task_id TEXT NOT NULL,
        question_id TEXT NOT NULL,
        file_id TEXT NOT NULL REFERENCES web_files(file_id) ON DELETE CASCADE,
        own INTEGER NOT NULL CHECK(own IN (0, 1)),
        PRIMARY KEY (task_id, question_id, file_id),
        FOREIGN KEY (task_id, question_id)
            REFERENCES web_questions(task_id, question_id) ON DELETE CASCADE
    ) STRICT""")
    op.execute("CREATE INDEX web_question_files_file ON web_question_files(file_id)")
    op.execute("""CREATE TABLE web_calls (
        call_id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES web_tasks(task_id) ON DELETE CASCADE,
        answer_id TEXT NOT NULL,
        place INTEGER NOT NULL,
        tool TEXT NOT NULL,
        args_json TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('done', 'failed')),
        result TEXT NOT NULL,
        file_id TEXT NOT NULL DEFAULT '',
        question_id TEXT NOT NULL DEFAULT '',
        created_at_epoch_ms INTEGER NOT NULL,
        UNIQUE (task_id, answer_id, place)
    ) STRICT""")


def downgrade() -> None:
    for table in ("web_calls", "web_question_files", "web_files", "web_options"):
        op.execute(f"DROP TABLE {table}")
    for column in reversed(_COLUMNS):
        op.execute(f"ALTER TABLE web_questions DROP COLUMN {column.split()[0]}")
