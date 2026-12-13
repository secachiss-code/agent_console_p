"""State revision 0014: imports and modules of the code index, and read indexes.

``down_revision`` is ``0013``. ``code_imports`` keeps what each import names and
``code_namespaces`` what each file declares, so a link can be resolved against
the whole project when only one of its ends changes. ``unfinished`` marks an
index pass that has saved files but has not published its revision. The saved
hash of every file with imports is cleared: the next pass reads them once more
and fills the new tables.
"""

from __future__ import annotations

from alembic import op

revision: str = "0014"
down_revision: str = "0013"
branch_labels = None
depends_on = None

_SCHEMA: tuple[str, ...] = (
    "ALTER TABLE project_revision ADD COLUMN unfinished INTEGER NOT NULL DEFAULT 0",
    """CREATE TABLE code_imports (
        symbol_id TEXT PRIMARY KEY REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
        file_path TEXT NOT NULL,
        specifier TEXT NOT NULL,
        hint TEXT,
        target_path TEXT
    ) STRICT, WITHOUT ROWID""",
    "CREATE INDEX idx_code_imports_file ON code_imports(file_path)",
    "CREATE INDEX idx_code_imports_target ON code_imports(target_path)",
    """CREATE TABLE code_namespaces (
        file_path TEXT NOT NULL REFERENCES code_files(path) ON DELETE CASCADE,
        namespace TEXT NOT NULL,
        external INTEGER NOT NULL,
        PRIMARY KEY (file_path, namespace)
    ) STRICT, WITHOUT ROWID""",
    "UPDATE code_files SET body_hash = '' WHERE language IN ('python', 'rust', 'csharp')",
    "CREATE INDEX idx_code_edges_dst ON code_edges(dst_symbol_id)",
    "CREATE INDEX idx_file_inventory_state ON file_inventory(state)",
    """CREATE INDEX idx_analysis_targets_state
        ON analysis_targets(state, extension_id, check_id)""",
    "CREATE INDEX idx_analysis_targets_key ON analysis_targets(input_key)",
    "CREATE INDEX idx_analysis_findings_place ON analysis_findings(path, line, col, rule)",
)
_UNDO: tuple[str, ...] = (
    "DROP INDEX idx_analysis_findings_place",
    "DROP INDEX idx_analysis_targets_key",
    "DROP INDEX idx_analysis_targets_state",
    "DROP INDEX idx_file_inventory_state",
    "DROP INDEX idx_code_edges_dst",
    "DROP TABLE code_namespaces",
    "DROP TABLE code_imports",
    "ALTER TABLE project_revision DROP COLUMN unfinished",
)


def upgrade() -> None:
    _run(_SCHEMA)


def downgrade() -> None:
    _run(_UNDO)


def _run(statements: tuple[str, ...]) -> None:
    op.execute("SAVEPOINT aconsole_links_0014")
    try:
        for statement in statements:
            op.execute(statement)
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_links_0014")
        raise
    finally:
        op.execute("RELEASE SAVEPOINT aconsole_links_0014")
