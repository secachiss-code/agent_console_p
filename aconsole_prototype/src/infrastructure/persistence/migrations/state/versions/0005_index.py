"""State revision 0005: the code graph, isolated knowledge, and quality runs.

``down_revision`` is ``0004``. ``code_files`` is the stable file identity
inside one project's ``state.db``; ``code_symbols`` and ``code_edges`` form
the technical code graph and reference only each other. ``kb_nodes`` and
``kb_edges`` form the separate human knowledge graph. ``files_fts`` stores
the searchable ``content_snippet`` for a project-relative POSIX ``path``
with ``unicode61`` tokenization. ``quality_runs`` keeps gate tier results.
``_ddl_batch`` wraps every statement of the revision in one savepoint so a
failure, including a missing FTS5 module, rolls back the whole revision.
Saved times are UTC epoch milliseconds.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from alembic import op

revision: str = "0005"
down_revision: str = "0004"
branch_labels = None
depends_on = None

_SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE code_files (
        path TEXT PRIMARY KEY,
        language TEXT NOT NULL,
        interface_hash TEXT NOT NULL,
        body_hash TEXT NOT NULL,
        loc INTEGER NOT NULL DEFAULT 0,
        complexity_cc REAL NOT NULL DEFAULT 0.0,
        last_indexed_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE code_symbols (
        symbol_id TEXT PRIMARY KEY,
        file_path TEXT NOT NULL REFERENCES code_files(path) ON DELETE CASCADE,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        line_start INTEGER NOT NULL,
        line_end INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE code_edges (
        src_symbol_id TEXT NOT NULL REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
        dst_symbol_id TEXT NOT NULL REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('imports', 'calls', 'inherits', 'project_ref')),
        PRIMARY KEY (src_symbol_id, dst_symbol_id, kind)
    ) STRICT
    """,
    """
    CREATE VIRTUAL TABLE files_fts USING fts5(path, content_snippet, tokenize='unicode61')
    """,
    """
    CREATE TABLE kb_nodes (
        kb_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('adr', 'fact', 'module_note')),
        title TEXT NOT NULL,
        vault_rel_path TEXT NOT NULL UNIQUE,
        verified_commit_oid TEXT,
        content_blake2b TEXT NOT NULL,
        updated_at_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE kb_edges (
        src_kb_id TEXT NOT NULL REFERENCES kb_nodes(kb_id) ON DELETE CASCADE,
        dst_kb_id TEXT NOT NULL REFERENCES kb_nodes(kb_id) ON DELETE CASCADE,
        kind TEXT NOT NULL DEFAULT 'relates',
        PRIMARY KEY (src_kb_id, dst_kb_id)
    ) STRICT
    """,
    """
    CREATE TABLE quality_runs (
        run_id TEXT PRIMARY KEY,
        tier INTEGER NOT NULL CHECK(tier IN (0, 1, 2, 3)),
        stack_profile TEXT NOT NULL,
        passed INTEGER NOT NULL CHECK(passed IN (0, 1)),
        findings_count INTEGER NOT NULL DEFAULT 0,
        findings_json TEXT NOT NULL DEFAULT '[]',
        duration_ms INTEGER NOT NULL,
        commit_oid TEXT,
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    "CREATE INDEX idx_code_symbols_file ON code_symbols(file_path)",
)


@contextmanager
def _ddl_batch() -> Generator[None]:
    op.execute("SAVEPOINT aconsole_index_0005")
    try:
        yield
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_index_0005")
        raise
    finally:
        op.execute("RELEASE SAVEPOINT aconsole_index_0005")


def upgrade() -> None:
    with _ddl_batch():
        for statement in _SCHEMA:
            op.execute(statement)


def downgrade() -> None:
    with _ddl_batch():
        op.execute("DROP INDEX idx_code_symbols_file")
        for table in (
            "quality_runs",
            "kb_edges",
            "kb_nodes",
            "files_fts",
            "code_edges",
            "code_symbols",
            "code_files",
        ):
            op.drop_table(table)
