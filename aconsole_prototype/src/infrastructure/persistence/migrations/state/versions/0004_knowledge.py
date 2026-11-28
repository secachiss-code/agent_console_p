"""State revision 0004: concepts, search cache, jobs, and provider cursors.

``down_revision`` is ``0003``. Tables follow dependency order.
``UNIQUE(concept_slug, revision_num)`` rejects a second row for one concept
and revision number. Inserts, deletes, updates, and upserts on
``search_cache`` project the query and answer into ``search_cache_fts``.
The insert trigger clears any previous FTS row for that hash so
``INSERT OR REPLACE`` does not keep stale text when the delete trigger
does not run. ``async_jobs.status`` matches ``JobStatus`` and includes
``queued`` so a later claim can move that job to ``running``.
``obscura_remote_threads`` stores the provider message cursor from the
dossier DDL: session, provider, remote conversation, and the last synced
local message. Ordinary STRICT tables are built in ``knowledge_ddl``.
Saved times are UTC epoch milliseconds.
"""

from __future__ import annotations

from alembic import op

from infrastructure.persistence.migrations.state import knowledge_ddl

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    knowledge_ddl.create_concept_documents()
    knowledge_ddl.create_concept_revisions()
    knowledge_ddl.create_concept_links()
    knowledge_ddl.create_search_cache()
    _create_search_cache_fts()
    knowledge_ddl.create_async_jobs()
    knowledge_ddl.create_session_messages()
    knowledge_ddl.create_obscura_remote_threads()


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_search_cache_au")
    op.execute("DROP TRIGGER IF EXISTS trg_search_cache_ad")
    op.execute("DROP TRIGGER IF EXISTS trg_search_cache_ai")
    op.drop_table("obscura_remote_threads")
    op.drop_table("session_messages")
    op.drop_table("async_jobs")
    op.drop_table("search_cache_fts")
    op.drop_table("search_cache")
    op.drop_table("concept_links")
    op.drop_table("concept_revisions")
    op.drop_table("concept_documents")


def _create_search_cache_fts() -> None:
    op.execute(
        " ".join(
            (
                "CREATE VIRTUAL TABLE search_cache_fts USING fts5(",
                "request_hash UNINDEXED, query_text, response_markdown,",
                "tokenize = 'porter unicode61')",
            )
        )
    )
    op.execute(
        " ".join(
            (
                "CREATE TRIGGER trg_search_cache_ai AFTER INSERT ON search_cache BEGIN",
                "DELETE FROM search_cache_fts WHERE request_hash = new.request_hash;",
                "INSERT INTO search_cache_fts(request_hash, query_text, response_markdown)",
                "VALUES (new.request_hash, new.query_text, new.response_markdown);",
                "END",
            )
        )
    )
    op.execute(
        " ".join(
            (
                "CREATE TRIGGER trg_search_cache_ad AFTER DELETE ON search_cache BEGIN",
                "DELETE FROM search_cache_fts WHERE request_hash = old.request_hash;",
                "END",
            )
        )
    )
    op.execute(
        " ".join(
            (
                "CREATE TRIGGER trg_search_cache_au AFTER UPDATE ON search_cache BEGIN",
                "DELETE FROM search_cache_fts WHERE request_hash = old.request_hash;",
                "INSERT INTO search_cache_fts(request_hash, query_text, response_markdown)",
                "VALUES (new.request_hash, new.query_text, new.response_markdown);",
                "END",
            )
        )
    )
