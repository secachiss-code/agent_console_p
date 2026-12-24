"""State revision 0024: language, role and function metrics of indexed files.

``code_file_facts`` keeps the automatic language and role of each indexed file
with the reason each was given (``*_source`` and ``*_detail``), the number of
inline tests (Rust ``#[test]``) and whether its functions could be measured.
``code_functions`` keeps the cyclomatic complexity of each function with the
lines of every branch point (``points``: JSON ``[[kind, line], …]``).
``code_role_overrides`` holds the roles a person set for a path or a folder.
``code_changes`` is the last change seen per path, timed when it was detected;
an equal reindex leaves it alone. ``code_baselines`` keeps the earlier text of
changed files for a project without Git, at most 100 MiB per project.
"""

from alembic import op

revision: str = "0024"
down_revision: str = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE code_file_facts (
        path TEXT PRIMARY KEY,
        language TEXT NOT NULL,
        language_source TEXT NOT NULL,
        language_detail TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL,
        role_source TEXT NOT NULL,
        role_detail TEXT NOT NULL DEFAULT '',
        lines INTEGER NOT NULL DEFAULT 0,
        inline_tests INTEGER NOT NULL DEFAULT 0,
        metrics TEXT NOT NULL DEFAULT 'unsupported'
            CHECK (metrics IN ('ok', 'unsupported', 'syntax_error'))
    ) STRICT""")
    op.execute("CREATE INDEX idx_code_file_facts_role ON code_file_facts(role, language)")
    op.execute("""CREATE TABLE code_functions (
        path TEXT NOT NULL,
        qualname TEXT NOT NULL,
        name TEXT NOT NULL,
        line_start INTEGER NOT NULL,
        line_end INTEGER NOT NULL,
        complexity INTEGER NOT NULL CHECK (complexity >= 1),
        points TEXT NOT NULL DEFAULT '[]',
        test INTEGER NOT NULL DEFAULT 0 CHECK (test IN (0, 1)),
        PRIMARY KEY (path, qualname, line_start)
    ) STRICT""")
    op.execute("CREATE INDEX idx_code_functions_complexity ON code_functions(complexity DESC)")
    op.execute("""CREATE TABLE code_role_overrides (
        pattern TEXT PRIMARY KEY,
        role TEXT NOT NULL,
        set_at_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""CREATE TABLE code_changes (
        path TEXT PRIMARY KEY,
        change TEXT NOT NULL CHECK (change IN ('added', 'modified', 'removed')),
        detected_at_ms INTEGER NOT NULL,
        body_hash TEXT NOT NULL DEFAULT '',
        previous_hash TEXT NOT NULL DEFAULT ''
    ) STRICT""")
    op.execute("CREATE INDEX idx_code_changes_time ON code_changes(detected_at_ms DESC)")
    op.execute("""CREATE TABLE code_baselines (
        path TEXT PRIMARY KEY,
        body_hash TEXT NOT NULL,
        text TEXT NOT NULL,
        size INTEGER NOT NULL,
        saved_at_ms INTEGER NOT NULL
    ) STRICT""")


def downgrade() -> None:
    for table in ("code_baselines", "code_changes", "code_role_overrides", "code_functions",
                  "code_file_facts"):
        op.execute(f"DROP TABLE {table}")
