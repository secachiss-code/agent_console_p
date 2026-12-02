"""STRICT tables for revision 0004, in dependency order.

``0004_knowledge`` creates the FTS table and the cache sync triggers.
Saved times are UTC epoch milliseconds.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

_CONCEPT_STATUSES = ("draft", "verified", "deprecated", "superseded")
_RESEARCH_MODES = ("perplexity_concept", "perplexity_deep", "manual")
_AUTHOR_ROLES = ("human", "agent", "system")
_JOB_KINDS = (
    "perplexity_deep",
    "gate_blast",
    "code_profile",
    "ci_run",
    "review_diff",
)
_JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
_MESSAGE_ROLES = ("user", "assistant", "system")
_CURSOR_PROVIDERS = ("perplexity", "chatgpt")


def create_concept_documents() -> None:
    _ = op.create_table(
        "concept_documents",
        sa.Column("slug", sa.Text(), primary_key=True),
        sa.Column("project_id", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "current_revision",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _text_in("status", _CONCEPT_STATUSES),
            name="ck_concept_documents_status",
        ),
        sqlite_strict=True,
    )


def create_concept_revisions() -> None:
    _ = op.create_table(
        "concept_revisions",
        sa.Column("revision_id", sa.Text(), primary_key=True),
        sa.Column(
            "concept_slug",
            sa.Text(),
            sa.ForeignKey("concept_documents.slug", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("revision_num", sa.Integer(), nullable=False),
        sa.Column("research_mode", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("markdown_content", sa.Text(), nullable=False),
        sa.Column(
            "sources_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("prompt_used", sa.Text(), nullable=True),
        sa.Column("verified_commit_oid", sa.Text(), nullable=True),
        sa.Column("author_role", sa.Text(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _text_in("research_mode", _RESEARCH_MODES),
            name="ck_concept_revisions_research_mode",
        ),
        sa.CheckConstraint(
            _text_in("author_role", _AUTHOR_ROLES),
            name="ck_concept_revisions_author_role",
        ),
        sa.UniqueConstraint("concept_slug", "revision_num"),
        sqlite_strict=True,
    )


def create_concept_links() -> None:
    _ = op.create_table(
        "concept_links",
        sa.Column(
            "concept_slug",
            sa.Text(),
            sa.ForeignKey("concept_documents.slug", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "plan_node_id",
            sa.Text(),
            sa.ForeignKey("plan_nodes.node_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("linked_revision_num", sa.Integer(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )


def create_search_cache() -> None:
    _ = op.create_table(
        "search_cache",
        sa.Column("request_hash", sa.Text(), primary_key=True),
        sa.Column("query_text", sa.Text(), nullable=False),
        sa.Column("focus_mode", sa.Text(), nullable=False),
        sa.Column("response_markdown", sa.Text(), nullable=False),
        sa.Column(
            "sources_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column(
            "ttl_seconds",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("86400"),
        ),
        sqlite_strict=True,
    )


def create_async_jobs() -> None:
    _ = op.create_table(
        "async_jobs",
        sa.Column("job_id", sa.Text(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("ref_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("progress_pct", sa.Integer(), nullable=False),
        sa.Column("stage_label", sa.Text(), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=True),
        sa.Column("error_json", sa.Text(), nullable=True),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(_text_in("kind", _JOB_KINDS), name="ck_async_jobs_kind"),
        sa.CheckConstraint(
            _text_in("status", _JOB_STATUSES),
            name="ck_async_jobs_status",
        ),
        sa.CheckConstraint(
            "progress_pct BETWEEN 0 AND 100",
            name="ck_async_jobs_progress_pct",
        ),
        sqlite_strict=True,
    )


def create_session_messages() -> None:
    _ = op.create_table(
        "session_messages",
        sa.Column("msg_id", sa.Text(), primary_key=True),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column(
            "parent_msg_id",
            sa.Text(),
            sa.ForeignKey("session_messages.msg_id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("compact_summary", sa.Text(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _text_in("role", _MESSAGE_ROLES),
            name="ck_session_messages_role",
        ),
        sqlite_strict=True,
    )


def create_obscura_remote_threads() -> None:
    _ = op.create_table(
        "obscura_remote_threads",
        sa.Column("local_session_id", sa.Text(), primary_key=True),
        sa.Column("provider", sa.Text(), primary_key=True),
        sa.Column("remote_conversation_id", sa.Text(), nullable=False),
        sa.Column("last_synced_local_msg_id", sa.Text(), nullable=True),
        sa.Column(
            "turn_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            _text_in("provider", _CURSOR_PROVIDERS),
            name="ck_obscura_remote_threads_provider",
        ),
        sqlite_strict=True,
    )


def _text_in(column: str, values: tuple[str, ...]) -> str:
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"
