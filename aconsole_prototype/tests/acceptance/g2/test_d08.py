from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from domain.enums.domain_enums import ActorRole, ApprovalStatus, JobStatus, NodeStatus
from infrastructure.persistence.migrations.state import upgrade

_PRIOR = (
    "approvals",
    "gate_receipts",
    "handovers",
    "node_attempts",
    "node_step_blocks",
    "plan_edges",
    "plan_inbox",
    "plan_nodes",
    "plan_topologies",
    "session_approval_rules",
    "work_sessions",
)
_CREATED = (
    "async_jobs",
    "concept_documents",
    "concept_links",
    "concept_revisions",
    "obscura_remote_threads",
    "search_cache",
    "search_cache_fts",
    "session_messages",
)
_APPLICATION = (
    "approvals",
    "async_jobs",
    "concept_documents",
    "concept_links",
    "concept_revisions",
    "gate_receipts",
    "handovers",
    "node_attempts",
    "node_step_blocks",
    "obscura_remote_threads",
    "plan_edges",
    "plan_inbox",
    "plan_nodes",
    "plan_topologies",
    "search_cache",
    "search_cache_fts",
    "session_approval_rules",
    "session_messages",
    "work_sessions",
)
_STRICT = tuple(name for name in _CREATED if name != "search_cache_fts")
_DUPLICATE_REVISION = (
    "UNIQUE constraint failed: concept_revisions.concept_slug, concept_revisions.revision_num"
)
_DUPLICATE_LINK = "UNIQUE constraint failed: concept_links.concept_slug, concept_links.plan_node_id"
_MISSING_ROW = "FOREIGN KEY constraint failed"
_BAD_STATUS = "CHECK constraint failed: ck_async_jobs_status"
_BAD_PROGRESS = "CHECK constraint failed: ck_async_jobs_progress_pct"
_BAD_PROVIDER = "CHECK constraint failed: ck_obscura_remote_threads_provider"
_CONCEPT_STATUSES = ("draft", "verified", "deprecated", "superseded")
_RESEARCH_MODES = ("perplexity_concept", "perplexity_deep", "manual")
_JOB_KINDS = ("perplexity_deep", "gate_blast", "code_profile", "ci_run", "review_diff")
_MESSAGE_ROLES = ("user", "assistant", "system")
_CURSOR_PROVIDERS = ("perplexity", "chatgpt")
_HASH = "hash-aconsole-beacon"
_INSERT_SESSION = " ".join(
    (
        "INSERT INTO work_sessions (",
        "session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_SESSION = " ".join(
    (
        "SELECT session_id, project_id, title, worktree_path, status, writer_tab_id,",
        "workspace_removed, is_isolated_worker, base_ref_oid, active_node_id,",
        "created_at_epoch_ms, updated_at_epoch_ms",
        "FROM work_sessions WHERE session_id = ?",
    )
)
_INSERT_PLAN = " ".join(
    (
        "INSERT INTO plan_topologies (",
        "plan_id, project_id, title, phase, baseline_nodes, gross_added,",
        "growth_limit_ratio, contract_sha256, gates_sha256, frozen_at_epoch_ms,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_PLAN = " ".join(
    (
        "SELECT plan_id, project_id, title, phase, baseline_nodes, gross_added,",
        "growth_limit_ratio, contract_sha256, gates_sha256, frozen_at_epoch_ms,",
        "created_at_epoch_ms, updated_at_epoch_ms",
        "FROM plan_topologies WHERE plan_id = ?",
    )
)
_INSERT_NODE = " ".join(
    (
        "INSERT INTO plan_nodes (",
        "node_id, plan_id, node_key, level, title, status,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_NODE = "SELECT * FROM plan_nodes WHERE node_id = ?"
_INSERT_APPROVAL = " ".join(
    (
        "INSERT INTO approvals (",
        "approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, risk_tags_json, status, resolved_by, created_at_epoch_ms,",
        "resolved_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_APPROVAL = " ".join(
    (
        "SELECT approval_id, session_id, nonce, tab_id, tool_name, command_summary,",
        "input_sha256, risk_tags_json, status, resolved_by, created_at_epoch_ms,",
        "resolved_at_epoch_ms FROM approvals WHERE approval_id = ?",
    )
)
_INSERT_CONCEPT = " ".join(
    (
        "INSERT INTO concept_documents (",
        "slug, project_id, title, status, current_revision,",
        "created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CONCEPT = " ".join(
    (
        "SELECT slug, project_id, title, status, current_revision,",
        "created_at_epoch_ms, updated_at_epoch_ms",
        "FROM concept_documents WHERE slug = ?",
    )
)
_INSERT_REVISION = " ".join(
    (
        "INSERT INTO concept_revisions (",
        "revision_id, concept_slug, revision_num, research_mode, summary,",
        "markdown_content, sources_json, prompt_used, verified_commit_oid,",
        "author_role, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_REVISIONS = " ".join(
    (
        "SELECT revision_id, concept_slug, revision_num, research_mode, summary,",
        "markdown_content, sources_json, prompt_used, verified_commit_oid,",
        "author_role, created_at_epoch_ms FROM concept_revisions",
        "ORDER BY revision_num, revision_id",
    )
)
_INSERT_LINK = " ".join(
    (
        "INSERT INTO concept_links (",
        "concept_slug, plan_node_id, linked_revision_num, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?)",
    )
)
_SELECT_LINKS = " ".join(
    (
        "SELECT concept_slug, plan_node_id, linked_revision_num, created_at_epoch_ms",
        "FROM concept_links ORDER BY concept_slug, plan_node_id",
    )
)
_INSERT_CACHE = " ".join(
    (
        "INSERT INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CACHE = " ".join(
    (
        "SELECT request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds FROM search_cache WHERE request_hash = ?",
    )
)
_UPDATE_CACHE = " ".join(
    (
        "UPDATE search_cache SET query_text = ?, response_markdown = ?",
        "WHERE request_hash = ?",
    )
)
_UPSERT_CACHE = " ".join(
    (
        "INSERT INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
        "ON CONFLICT(request_hash) DO UPDATE SET",
        "query_text = excluded.query_text,",
        "response_markdown = excluded.response_markdown",
    )
)
_REPLACE_CACHE = " ".join(
    (
        "INSERT OR REPLACE INTO search_cache (",
        "request_hash, query_text, focus_mode, response_markdown, sources_json,",
        "created_at_epoch_ms, ttl_seconds) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_DELETE_CACHE = "DELETE FROM search_cache WHERE request_hash = ?"
_MATCH = "SELECT request_hash FROM search_cache_fts WHERE search_cache_fts MATCH ?"
_INSERT_JOB = " ".join(
    (
        "INSERT INTO async_jobs (",
        "job_id, kind, ref_id, status, progress_pct, stage_label,",
        "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_JOBS = " ".join(
    (
        "SELECT job_id, kind, ref_id, status, progress_pct, stage_label,",
        "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms",
        "FROM async_jobs ORDER BY created_at_epoch_ms, job_id",
    )
)
_INSERT_MESSAGE = " ".join(
    (
        "INSERT INTO session_messages (",
        "msg_id, session_id, parent_msg_id, role, provider, compact_summary,",
        "created_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_MESSAGES = " ".join(
    (
        "SELECT msg_id, session_id, parent_msg_id, role, provider, compact_summary,",
        "created_at_epoch_ms FROM session_messages ORDER BY msg_id",
    )
)
_INSERT_CURSOR = " ".join(
    (
        "INSERT INTO obscura_remote_threads (",
        "local_session_id, provider, remote_conversation_id,",
        "last_synced_local_msg_id, turn_count, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CURSORS = " ".join(
    (
        "SELECT local_session_id, provider, remote_conversation_id,",
        "last_synced_local_msg_id, turn_count, updated_at_epoch_ms",
        "FROM obscura_remote_threads ORDER BY local_session_id, provider",
    )
)
_CATALOG = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
)
_TRIGGERS = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'trigger' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
)


@dataclass(frozen=True, slots=True)
class _Session:
    session_id: str
    project_id: str
    title: str
    worktree_path: str
    status: str
    writer_tab_id: str | None
    workspace_removed: int
    is_isolated_worker: int
    base_ref_oid: str | None
    active_node_id: str | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


_SESSION = _Session(
    session_id="s1",
    project_id="prj_s1",
    title="Session s1",
    worktree_path="/work/s1",
    status="active",
    writer_tab_id="tab-1a",
    workspace_removed=0,
    is_isolated_worker=0,
    base_ref_oid="oid-s1",
    active_node_id="nod_index",
    created_at_epoch_ms=1_700_000_000_001,
    updated_at_epoch_ms=1_700_000_000_011,
)


@dataclass(frozen=True, slots=True)
class _Plan:
    plan_id: str
    project_id: str
    title: str
    phase: str
    baseline_nodes: int
    gross_added: int
    growth_limit_ratio: float
    contract_sha256: str | None
    gates_sha256: str | None
    frozen_at_epoch_ms: int | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


_PLAN = _Plan(
    plan_id="pln_control",
    project_id="prj_s1",
    title="Control plan",
    phase="frozen",
    baseline_nodes=7,
    gross_added=2,
    growth_limit_ratio=0.25,
    contract_sha256="sha_contract",
    gates_sha256="sha_gates",
    frozen_at_epoch_ms=1_700_000_000_100,
    created_at_epoch_ms=1_700_000_000_050,
    updated_at_epoch_ms=1_700_000_000_080,
)
_NODE_ID = "nod_index"


@dataclass(frozen=True, slots=True)
class _Approval:
    approval_id: str
    session_id: str
    nonce: str
    tab_id: str
    tool_name: str
    command_summary: str
    input_sha256: str
    risk_tags_json: str
    status: str
    resolved_by: str | None
    created_at_epoch_ms: int
    resolved_at_epoch_ms: int | None


_APPROVAL = _Approval(
    approval_id="approval-control",
    session_id="s1",
    nonce="nonce-control",
    tab_id="tab-1a",
    tool_name="shell",
    command_summary="git status",
    input_sha256="digest-control",
    risk_tags_json='["network"]',
    status=ApprovalStatus.APPROVED.value,
    resolved_by="user",
    created_at_epoch_ms=1_700_000_000_201,
    resolved_at_epoch_ms=1_700_000_000_250,
)


@dataclass(frozen=True, slots=True)
class _Concept:
    slug: str
    project_id: str
    title: str
    status: str
    current_revision: int
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


_CONCEPT = _Concept(
    slug="index-strategy",
    project_id="prj_s1",
    title="Index strategy",
    status="draft",
    current_revision=1,
    created_at_epoch_ms=1_700_000_000_401,
    updated_at_epoch_ms=1_700_000_000_402,
)


@dataclass(frozen=True, slots=True)
class _Revision:
    revision_id: str
    concept_slug: str
    revision_num: int
    research_mode: str
    summary: str
    markdown_content: str
    sources_json: str
    prompt_used: str | None
    verified_commit_oid: str | None
    author_role: str
    created_at_epoch_ms: int


def _revision(
    revision_id: str,
    revision_num: int,
    *,
    slug: str = _CONCEPT.slug,
    summary: str = "Index notes",
    mode: str = "manual",
    author: str = ActorRole.HUMAN.value,
    created_at_epoch_ms: int = 1_700_000_000_411,
) -> _Revision:
    return _Revision(
        revision_id=revision_id,
        concept_slug=slug,
        revision_num=revision_num,
        research_mode=mode,
        summary=summary,
        markdown_content=f"# {summary}",
        sources_json="[]",
        prompt_used=None,
        verified_commit_oid=None,
        author_role=author,
        created_at_epoch_ms=created_at_epoch_ms,
    )


_REV1 = _revision("rev-index-1", 1, summary="First index")
_REV_DUP = _revision(
    "rev-index-1b",
    1,
    summary="Duplicate index",
    created_at_epoch_ms=1_700_000_000_412,
)
_REV2 = _revision(
    "rev-index-2",
    2,
    summary="Second index",
    mode="perplexity_concept",
    author=ActorRole.AGENT.value,
    created_at_epoch_ms=1_700_000_000_413,
)
_REV_MISSING = _revision("rev-missing", 1, slug="missing-slug")


@dataclass(frozen=True, slots=True)
class _Link:
    concept_slug: str
    plan_node_id: str
    linked_revision_num: int
    created_at_epoch_ms: int


_LINK = _Link(
    concept_slug=_CONCEPT.slug,
    plan_node_id=_NODE_ID,
    linked_revision_num=2,
    created_at_epoch_ms=1_700_000_000_421,
)
_LINK_MISSING = _Link(
    concept_slug=_CONCEPT.slug,
    plan_node_id="nod_missing",
    linked_revision_num=2,
    created_at_epoch_ms=1_700_000_000_422,
)


@dataclass(frozen=True, slots=True)
class _Cache:
    request_hash: str
    query_text: str
    focus_mode: str
    response_markdown: str
    sources_json: str
    created_at_epoch_ms: int
    ttl_seconds: int


_CACHE = _Cache(
    request_hash=_HASH,
    query_text="aconsole beacon",
    focus_mode="internet",
    response_markdown="indexed answer",
    sources_json="[]",
    created_at_epoch_ms=1_700_000_000_501,
    ttl_seconds=86400,
)


@dataclass(frozen=True, slots=True)
class _Job:
    job_id: str
    kind: str
    ref_id: str | None
    status: str
    progress_pct: int
    stage_label: str
    result_json: str | None
    error_json: str | None
    created_at_epoch_ms: int
    updated_at_epoch_ms: int


def _job(status: str, created_at_epoch_ms: int) -> _Job:
    return _Job(
        job_id=f"job-{status}",
        kind="perplexity_deep",
        ref_id=_CONCEPT.slug,
        status=status,
        progress_pct=0,
        stage_label=status,
        result_json=None,
        error_json=None,
        created_at_epoch_ms=created_at_epoch_ms,
        updated_at_epoch_ms=created_at_epoch_ms,
    )


_JOBS = tuple(
    _job(status.value, 1_700_000_000_600 + index) for index, status in enumerate(JobStatus)
)
_BAD_JOB = _job("pending", 1_700_000_000_690)
_RANGE_JOB = _Job(
    job_id="job-range",
    kind="perplexity_deep",
    ref_id=_CONCEPT.slug,
    status=JobStatus.QUEUED.value,
    progress_pct=101,
    stage_label="range",
    result_json=None,
    error_json=None,
    created_at_epoch_ms=1_700_000_000_691,
    updated_at_epoch_ms=1_700_000_000_691,
)


@dataclass(frozen=True, slots=True)
class _Message:
    msg_id: str
    session_id: str
    parent_msg_id: str | None
    role: str
    provider: str
    compact_summary: str
    created_at_epoch_ms: int


_MSG1 = _Message(
    msg_id="msg-1",
    session_id=_SESSION.session_id,
    parent_msg_id=None,
    role="user",
    provider="perplexity",
    compact_summary="aconsole beacon",
    created_at_epoch_ms=1_700_000_000_701,
)
_MSG2 = _Message(
    msg_id="msg-2",
    session_id=_SESSION.session_id,
    parent_msg_id="msg-1",
    role="assistant",
    provider="perplexity",
    compact_summary="indexed answer",
    created_at_epoch_ms=1_700_000_000_702,
)
_MESSAGES = (_MSG1, _MSG2)


@dataclass(frozen=True, slots=True)
class _Cursor:
    local_session_id: str
    provider: str
    remote_conversation_id: str
    last_synced_local_msg_id: str | None
    turn_count: int
    updated_at_epoch_ms: int


_CURSOR = _Cursor(
    local_session_id=_SESSION.session_id,
    provider="perplexity",
    remote_conversation_id="conv-1",
    last_synced_local_msg_id=_MSG2.msg_id,
    turn_count=2,
    updated_at_epoch_ms=1_700_000_000_711,
)
_BAD_CURSOR = _Cursor(
    local_session_id=_SESSION.session_id,
    provider="claude",
    remote_conversation_id="conv-claude",
    last_synced_local_msg_id=_MSG2.msg_id,
    turn_count=1,
    updated_at_epoch_ms=1_700_000_000_712,
)


@dataclass(frozen=True, slots=True)
class _Column:
    name: str
    type_name: str
    notnull: int
    default: str | None
    pk: int


@dataclass(frozen=True, slots=True)
class _ForeignKey:
    column: str
    refers_table: str
    refers_column: str
    on_delete: str


_CONCEPT_COLUMNS = (
    _Column("slug", "TEXT", 1, None, 1),
    _Column("project_id", "TEXT", 1, None, 0),
    _Column("title", "TEXT", 1, None, 0),
    _Column("status", "TEXT", 1, None, 0),
    _Column("current_revision", "INTEGER", 1, "1", 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
    _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
)
_REVISION_COLUMNS = (
    _Column("revision_id", "TEXT", 1, None, 1),
    _Column("concept_slug", "TEXT", 1, None, 0),
    _Column("revision_num", "INTEGER", 1, None, 0),
    _Column("research_mode", "TEXT", 1, None, 0),
    _Column("summary", "TEXT", 1, None, 0),
    _Column("markdown_content", "TEXT", 1, None, 0),
    _Column("sources_json", "TEXT", 1, "'[]'", 0),
    _Column("prompt_used", "TEXT", 0, None, 0),
    _Column("verified_commit_oid", "TEXT", 0, None, 0),
    _Column("author_role", "TEXT", 1, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
)
_LINK_COLUMNS = (
    _Column("concept_slug", "TEXT", 1, None, 1),
    _Column("plan_node_id", "TEXT", 1, None, 2),
    _Column("linked_revision_num", "INTEGER", 1, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
)
_CACHE_COLUMNS = (
    _Column("request_hash", "TEXT", 1, None, 1),
    _Column("query_text", "TEXT", 1, None, 0),
    _Column("focus_mode", "TEXT", 1, None, 0),
    _Column("response_markdown", "TEXT", 1, None, 0),
    _Column("sources_json", "TEXT", 1, "'[]'", 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
    _Column("ttl_seconds", "INTEGER", 1, "86400", 0),
)
_JOB_COLUMNS = (
    _Column("job_id", "TEXT", 1, None, 1),
    _Column("kind", "TEXT", 1, None, 0),
    _Column("ref_id", "TEXT", 0, None, 0),
    _Column("status", "TEXT", 1, None, 0),
    _Column("progress_pct", "INTEGER", 1, None, 0),
    _Column("stage_label", "TEXT", 1, None, 0),
    _Column("result_json", "TEXT", 0, None, 0),
    _Column("error_json", "TEXT", 0, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
    _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
)
_MESSAGE_COLUMNS = (
    _Column("msg_id", "TEXT", 1, None, 1),
    _Column("session_id", "TEXT", 1, None, 0),
    _Column("parent_msg_id", "TEXT", 0, None, 0),
    _Column("role", "TEXT", 1, None, 0),
    _Column("provider", "TEXT", 1, None, 0),
    _Column("compact_summary", "TEXT", 1, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
)
_CURSOR_COLUMNS = (
    _Column("local_session_id", "TEXT", 1, None, 1),
    _Column("provider", "TEXT", 1, None, 2),
    _Column("remote_conversation_id", "TEXT", 1, None, 0),
    _Column("last_synced_local_msg_id", "TEXT", 0, None, 0),
    _Column("turn_count", "INTEGER", 1, "0", 0),
    _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
)
_REVISION_FK = (_ForeignKey("concept_slug", "concept_documents", "slug", "CASCADE"),)
_LINK_FK = (
    _ForeignKey("concept_slug", "concept_documents", "slug", "CASCADE"),
    _ForeignKey("plan_node_id", "plan_nodes", "node_id", "CASCADE"),
)
_MESSAGE_FK = (_ForeignKey("parent_msg_id", "session_messages", "msg_id", "SET NULL"),)


def test_revision_0004_keeps_approval_rejects_duplicate_and_follows_cache(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0003")
    connection = _connect(database)
    try:
        _insert_session(connection)
        _insert_plan(connection)
        _insert_node(connection)
        _insert_approval(connection, _APPROVAL)
        connection.commit()
        before_session = _session(connection)
        before_plan = _plan(connection)
        before_node = _node(connection)
        before_approval = _approval(connection)
        assert before_session == _SESSION
        assert before_plan == _PLAN
        assert before_approval == _APPROVAL
        assert _revision_num(connection) == "0003"
        assert _count(connection, "SELECT COUNT(*) FROM approvals") == 1
        prior_sql = _table_sql(connection, _PRIOR)
        assert "concept_documents" not in dict(_catalog(connection))
    finally:
        connection.close()

    upgrade(database, "0004")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0004"
        assert _application_tables(connection) == _APPLICATION
        assert _table_sql(connection, _PRIOR) == prior_sql
        assert _session(connection) == before_session
        assert _plan(connection) == before_plan
        assert _node(connection) == before_node
        assert _approval(connection) == before_approval
        _assert_schema(connection)
        kept_sql = _table_sql(connection, _CREATED)
        kept_triggers = _trigger_sql(connection)

        _insert_concept(connection, _CONCEPT)
        _insert_revision(connection, _REV1)
        connection.commit()
        assert _concept(connection) == _CONCEPT
        assert _revisions(connection) == (_REV1,)

        _expect_error(
            connection,
            lambda: _insert_revision(connection, _REV_DUP),
            _DUPLICATE_REVISION,
        )
        assert _revisions(connection) == (_REV1,)

        _insert_revision(connection, _REV2)
        connection.commit()
        assert _revisions(connection) == (_REV1, _REV2)
        assert _concept(connection) == _CONCEPT

        _expect_error(
            connection,
            lambda: _insert_revision(connection, _REV_MISSING),
            _MISSING_ROW,
        )
        assert _revisions(connection) == (_REV1, _REV2)

        _insert_link(connection, _LINK)
        connection.commit()
        assert _links(connection) == (_LINK,)
        _expect_error(connection, lambda: _insert_link(connection, _LINK), _DUPLICATE_LINK)
        _expect_error(
            connection,
            lambda: _insert_link(connection, _LINK_MISSING),
            _MISSING_ROW,
        )
        assert _links(connection) == (_LINK,)

        assert _match(connection, "beacon") == ()
        _insert_cache(connection, _CACHE)
        connection.commit()
        assert _cache(connection) == _CACHE
        assert _match(connection, "beacon") == (_CACHE.request_hash,)
        assert _count(connection, "SELECT COUNT(*) FROM search_cache_fts") == 1
        _delete_cache(connection)
        connection.commit()
        assert _cache(connection) is None
        assert _match(connection, "beacon") == ()
        assert _count(connection, "SELECT COUNT(*) FROM search_cache") == 0
        assert _count(connection, "SELECT COUNT(*) FROM search_cache_fts") == 0

        _insert_cache(connection, _CACHE)
        connection.commit()
        _retarget_cache(connection, "quiet term", "flare signal")
        connection.commit()
        assert _match(connection, "beacon") == ()
        assert _match(connection, "quiet") == (_CACHE.request_hash,)
        assert _match(connection, "flare") == (_CACHE.request_hash,)
        _upsert_cache(connection, _CACHE.query_text, _CACHE.response_markdown)
        connection.commit()
        assert _match(connection, "quiet") == ()
        assert _match(connection, "flare") == ()
        assert _match(connection, "beacon") == (_CACHE.request_hash,)
        assert _count(connection, "SELECT COUNT(*) FROM search_cache_fts") == 1
        _replace_cache(connection, "aconsole lantern", "lantern answer")
        connection.commit()
        assert _match(connection, "beacon") == ()
        assert _match(connection, "lantern") == (_CACHE.request_hash,)
        assert _count(connection, "SELECT COUNT(*) FROM search_cache") == 1
        _delete_cache(connection)
        connection.commit()
        assert _match(connection, "lantern") == ()
        assert _count(connection, "SELECT COUNT(*) FROM search_cache_fts") == 0

        for row in _JOBS:
            _insert_job(connection, row)
        connection.commit()
        assert _jobs(connection) == _JOBS
        _expect_error(connection, lambda: _insert_job(connection, _BAD_JOB), _BAD_STATUS)
        _expect_error(connection, lambda: _insert_job(connection, _RANGE_JOB), _BAD_PROGRESS)
        assert _jobs(connection) == _JOBS

        _insert_message(connection, _MSG1)
        _insert_message(connection, _MSG2)
        _insert_cursor(connection, _CURSOR)
        connection.commit()
        assert _messages(connection) == _MESSAGES
        assert _cursors(connection) == (_CURSOR,)
        _expect_error(
            connection,
            lambda: _insert_cursor(connection, _BAD_CURSOR),
            _BAD_PROVIDER,
        )
        assert _approval(connection) == before_approval
        assert _cursors(connection) == (_CURSOR,)
    finally:
        connection.close()

    upgrade(database, "0004")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0004"
        assert _table_sql(connection, _PRIOR) == prior_sql
        assert _table_sql(connection, _CREATED) == kept_sql
        assert _trigger_sql(connection) == kept_triggers
        assert _session(connection) == before_session
        assert _plan(connection) == before_plan
        assert _node(connection) == before_node
        assert _approval(connection) == before_approval
        assert _concept(connection) == _CONCEPT
        assert _revisions(connection) == (_REV1, _REV2)
        assert _links(connection) == (_LINK,)
        assert _jobs(connection) == _JOBS
        assert _messages(connection) == _MESSAGES
        assert _cursors(connection) == (_CURSOR,)
        assert _cache(connection) is None
        assert _match(connection, "beacon") == ()
        assert _count(connection, "SELECT COUNT(*) FROM search_cache_fts") == 0
    finally:
        connection.close()


def _assert_schema(connection: sqlite3.Connection) -> None:
    sql = dict(_catalog(connection))
    for name in _STRICT:
        assert "STRICT" in sql[name]
        assert _strict(connection, name) == 1
        assert _table_kind(connection, name) == "table"
    assert _strict(connection, "search_cache_fts") == 0
    assert _table_kind(connection, "search_cache_fts") == "virtual"
    fts_sql = " ".join(sql["search_cache_fts"].split())
    assert "request_hash UNINDEXED" in fts_sql
    assert "query_text" in fts_sql
    assert "response_markdown" in fts_sql
    assert "porter unicode61" in fts_sql
    assert _columns(connection, "concept_documents") == _CONCEPT_COLUMNS
    assert _columns(connection, "concept_revisions") == _REVISION_COLUMNS
    assert _columns(connection, "concept_links") == _LINK_COLUMNS
    assert _columns(connection, "search_cache") == _CACHE_COLUMNS
    assert _columns(connection, "async_jobs") == _JOB_COLUMNS
    assert _columns(connection, "session_messages") == _MESSAGE_COLUMNS
    assert _columns(connection, "obscura_remote_threads") == _CURSOR_COLUMNS
    assert tuple(column.name for column in _columns(connection, "search_cache_fts")) == (
        "request_hash",
        "query_text",
        "response_markdown",
    )
    assert _quoted_in(sql["concept_documents"], "status") == _CONCEPT_STATUSES
    assert _quoted_in(sql["concept_revisions"], "research_mode") == _RESEARCH_MODES
    assert _quoted_in(sql["concept_revisions"], "author_role") == tuple(
        item.value for item in ActorRole
    )
    assert _quoted_in(sql["async_jobs"], "kind") == _JOB_KINDS
    assert _quoted_in(sql["async_jobs"], "status") == tuple(item.value for item in JobStatus)
    assert "progress_pct BETWEEN 0 AND 100" in " ".join(sql["async_jobs"].split())
    assert _quoted_in(sql["session_messages"], "role") == _MESSAGE_ROLES
    assert _quoted_in(sql["obscura_remote_threads"], "provider") == _CURSOR_PROVIDERS
    assert _primary_key(connection, "concept_documents") == ("slug",)
    assert _primary_key(connection, "concept_revisions") == ("revision_id",)
    assert _primary_key(connection, "concept_links") == ("concept_slug", "plan_node_id")
    assert _primary_key(connection, "search_cache") == ("request_hash",)
    assert _primary_key(connection, "async_jobs") == ("job_id",)
    assert _primary_key(connection, "session_messages") == ("msg_id",)
    assert _primary_key(connection, "obscura_remote_threads") == (
        "local_session_id",
        "provider",
    )
    assert _unique_keys(connection, "concept_revisions") == (("concept_slug", "revision_num"),)
    assert _unique_keys(connection, "concept_documents") == ()
    assert _unique_keys(connection, "concept_links") == ()
    assert _foreign_keys(connection, "concept_revisions") == _REVISION_FK
    assert _foreign_keys(connection, "concept_links") == _LINK_FK
    assert _foreign_keys(connection, "session_messages") == _MESSAGE_FK
    assert _foreign_keys(connection, "search_cache") == ()
    assert _foreign_keys(connection, "async_jobs") == ()
    assert _foreign_keys(connection, "obscura_remote_threads") == ()
    triggers = dict(_trigger_sql(connection))
    assert tuple(triggers) == (
        "trg_search_cache_ad",
        "trg_search_cache_ai",
        "trg_search_cache_au",
    )
    inserted = _compact(triggers["trg_search_cache_ai"])
    deleted = _compact(triggers["trg_search_cache_ad"])
    updated = _compact(triggers["trg_search_cache_au"])
    assert "AFTER INSERT ON search_cache" in inserted
    assert "DELETE FROM search_cache_fts WHERE request_hash = new.request_hash" in inserted
    assert "new.query_text" in inserted
    assert "new.response_markdown" in inserted
    assert "AFTER DELETE ON search_cache" in deleted
    assert "DELETE FROM search_cache_fts WHERE request_hash = old.request_hash" in deleted
    assert "AFTER UPDATE ON search_cache" in updated
    assert "old.request_hash" in updated
    assert "new.query_text" in updated
    assert "new.response_markdown" in updated


def _expect_error(
    connection: sqlite3.Connection,
    action: Callable[[], None],
    message: str,
) -> None:
    try:
        action()
    except sqlite3.IntegrityError as exc:
        found = str(exc)
    else:
        raise AssertionError(message)
    connection.rollback()
    assert found == message


def _insert_session(connection: sqlite3.Connection) -> None:
    row = _SESSION
    _ = connection.execute(
        _INSERT_SESSION,
        (
            row.session_id,
            row.project_id,
            row.title,
            row.worktree_path,
            row.status,
            row.writer_tab_id,
            row.workspace_removed,
            row.is_isolated_worker,
            row.base_ref_oid,
            row.active_node_id,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_plan(connection: sqlite3.Connection) -> None:
    row = _PLAN
    _ = connection.execute(
        _INSERT_PLAN,
        (
            row.plan_id,
            row.project_id,
            row.title,
            row.phase,
            row.baseline_nodes,
            row.gross_added,
            row.growth_limit_ratio,
            row.contract_sha256,
            row.gates_sha256,
            row.frozen_at_epoch_ms,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_node(connection: sqlite3.Connection) -> None:
    _ = connection.execute(
        _INSERT_NODE,
        (
            _NODE_ID,
            _PLAN.plan_id,
            "index",
            1,
            "Index strategy",
            NodeStatus.PENDING.value,
            1_700_000_000_090,
            1_700_000_000_091,
        ),
    )


def _insert_approval(connection: sqlite3.Connection, row: _Approval) -> None:
    _ = connection.execute(
        _INSERT_APPROVAL,
        (
            row.approval_id,
            row.session_id,
            row.nonce,
            row.tab_id,
            row.tool_name,
            row.command_summary,
            row.input_sha256,
            row.risk_tags_json,
            row.status,
            row.resolved_by,
            row.created_at_epoch_ms,
            row.resolved_at_epoch_ms,
        ),
    )


def _insert_concept(connection: sqlite3.Connection, row: _Concept) -> None:
    _ = connection.execute(
        _INSERT_CONCEPT,
        (
            row.slug,
            row.project_id,
            row.title,
            row.status,
            row.current_revision,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_revision(connection: sqlite3.Connection, row: _Revision) -> None:
    _ = connection.execute(
        _INSERT_REVISION,
        (
            row.revision_id,
            row.concept_slug,
            row.revision_num,
            row.research_mode,
            row.summary,
            row.markdown_content,
            row.sources_json,
            row.prompt_used,
            row.verified_commit_oid,
            row.author_role,
            row.created_at_epoch_ms,
        ),
    )


def _insert_link(connection: sqlite3.Connection, row: _Link) -> None:
    _ = connection.execute(
        _INSERT_LINK,
        (row.concept_slug, row.plan_node_id, row.linked_revision_num, row.created_at_epoch_ms),
    )


def _insert_cache(connection: sqlite3.Connection, row: _Cache) -> None:
    _ = connection.execute(
        _INSERT_CACHE,
        (
            row.request_hash,
            row.query_text,
            row.focus_mode,
            row.response_markdown,
            row.sources_json,
            row.created_at_epoch_ms,
            row.ttl_seconds,
        ),
    )


def _retarget_cache(connection: sqlite3.Connection, query_text: str, response: str) -> None:
    _ = connection.execute(_UPDATE_CACHE, (query_text, response, _HASH))


def _upsert_cache(connection: sqlite3.Connection, query_text: str, response: str) -> None:
    row = _CACHE
    _ = connection.execute(
        _UPSERT_CACHE,
        (
            row.request_hash,
            query_text,
            row.focus_mode,
            response,
            row.sources_json,
            row.created_at_epoch_ms,
            row.ttl_seconds,
        ),
    )


def _replace_cache(connection: sqlite3.Connection, query_text: str, response: str) -> None:
    row = _CACHE
    _ = connection.execute(
        _REPLACE_CACHE,
        (
            row.request_hash,
            query_text,
            row.focus_mode,
            response,
            row.sources_json,
            row.created_at_epoch_ms,
            row.ttl_seconds,
        ),
    )


def _delete_cache(connection: sqlite3.Connection) -> None:
    _ = connection.execute(_DELETE_CACHE, (_HASH,))


def _insert_job(connection: sqlite3.Connection, row: _Job) -> None:
    _ = connection.execute(
        _INSERT_JOB,
        (
            row.job_id,
            row.kind,
            row.ref_id,
            row.status,
            row.progress_pct,
            row.stage_label,
            row.result_json,
            row.error_json,
            row.created_at_epoch_ms,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_message(connection: sqlite3.Connection, row: _Message) -> None:
    _ = connection.execute(
        _INSERT_MESSAGE,
        (
            row.msg_id,
            row.session_id,
            row.parent_msg_id,
            row.role,
            row.provider,
            row.compact_summary,
            row.created_at_epoch_ms,
        ),
    )


def _insert_cursor(connection: sqlite3.Connection, row: _Cursor) -> None:
    _ = connection.execute(
        _INSERT_CURSOR,
        (
            row.local_session_id,
            row.provider,
            row.remote_conversation_id,
            row.last_synced_local_msg_id,
            row.turn_count,
            row.updated_at_epoch_ms,
        ),
    )


def _session(connection: sqlite3.Connection) -> _Session:
    row = _row(connection, _SELECT_SESSION, (_SESSION.session_id,))
    if row is None or len(row) != 12:
        raise AssertionError("session")
    created_at, updated_at = row[10], row[11]
    removed, isolated = row[6], row[7]
    if not isinstance(created_at, int) or not isinstance(updated_at, int):
        raise AssertionError("session clock")
    if not isinstance(removed, int) or not isinstance(isolated, int):
        raise AssertionError("session flags")
    return _Session(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        _text(row[4]),
        _optional_text(row[5]),
        removed,
        isolated,
        _optional_text(row[8]),
        _optional_text(row[9]),
        created_at,
        updated_at,
    )


def _plan(connection: sqlite3.Connection) -> _Plan:
    row = _row(connection, _SELECT_PLAN, (_PLAN.plan_id,))
    if row is None or len(row) != 12:
        raise AssertionError("control plan")
    baseline, gross = row[4], row[5]
    created_at, updated_at = row[10], row[11]
    if not isinstance(baseline, int) or not isinstance(gross, int):
        raise AssertionError("plan counts")
    if not isinstance(created_at, int) or not isinstance(updated_at, int):
        raise AssertionError("plan clock")
    return _Plan(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        baseline,
        gross,
        _real(row[6]),
        _optional_text(row[7]),
        _optional_text(row[8]),
        _optional_int(row[9]),
        created_at,
        updated_at,
    )


def _node(connection: sqlite3.Connection) -> tuple[object, ...]:
    row = _row(connection, _SELECT_NODE, (_NODE_ID,))
    if row is None:
        raise AssertionError("node")
    return row


def _approval(connection: sqlite3.Connection) -> _Approval:
    row = _row(connection, _SELECT_APPROVAL, (_APPROVAL.approval_id,))
    if row is None or len(row) != 12 or not isinstance(row[10], int):
        raise AssertionError("approval")
    return _Approval(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        _text(row[4]),
        _text(row[5]),
        _text(row[6]),
        _text(row[7]),
        _text(row[8]),
        _optional_text(row[9]),
        row[10],
        _optional_int(row[11]),
    )


def _concept(connection: sqlite3.Connection) -> _Concept:
    row = _row(connection, _SELECT_CONCEPT, (_CONCEPT.slug,))
    if row is None or len(row) != 7:
        raise AssertionError("concept")
    current, created_at, updated_at = row[4], row[5], row[6]
    if not isinstance(current, int) or not isinstance(created_at, int):
        raise AssertionError("concept clock")
    if not isinstance(updated_at, int):
        raise AssertionError("concept clock")
    return _Concept(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        current,
        created_at,
        updated_at,
    )


def _revisions(connection: sqlite3.Connection) -> tuple[_Revision, ...]:
    found: list[_Revision] = []
    for row in _rows(connection, _SELECT_REVISIONS):
        if len(row) != 11 or not isinstance(row[2], int) or not isinstance(row[10], int):
            raise AssertionError("revision row")
        found.append(
            _Revision(
                _text(row[0]),
                _text(row[1]),
                row[2],
                _text(row[3]),
                _text(row[4]),
                _text(row[5]),
                _text(row[6]),
                _optional_text(row[7]),
                _optional_text(row[8]),
                _text(row[9]),
                row[10],
            )
        )
    return tuple(found)


def _links(connection: sqlite3.Connection) -> tuple[_Link, ...]:
    found: list[_Link] = []
    for row in _rows(connection, _SELECT_LINKS):
        if len(row) != 4 or not isinstance(row[2], int) or not isinstance(row[3], int):
            raise AssertionError("link row")
        found.append(_Link(_text(row[0]), _text(row[1]), row[2], row[3]))
    return tuple(found)


def _cache(connection: sqlite3.Connection) -> _Cache | None:
    row = _row(connection, _SELECT_CACHE, (_HASH,))
    if row is None:
        return None
    if len(row) != 7 or not isinstance(row[5], int) or not isinstance(row[6], int):
        raise AssertionError("cache row")
    return _Cache(
        _text(row[0]),
        _text(row[1]),
        _text(row[2]),
        _text(row[3]),
        _text(row[4]),
        row[5],
        row[6],
    )


def _jobs(connection: sqlite3.Connection) -> tuple[_Job, ...]:
    found: list[_Job] = []
    for row in _rows(connection, _SELECT_JOBS):
        if (
            len(row) != 10
            or not isinstance(row[4], int)
            or not isinstance(row[8], int)
            or not isinstance(row[9], int)
        ):
            raise AssertionError("job row")
        found.append(
            _Job(
                _text(row[0]),
                _text(row[1]),
                _optional_text(row[2]),
                _text(row[3]),
                row[4],
                _text(row[5]),
                _optional_text(row[6]),
                _optional_text(row[7]),
                row[8],
                row[9],
            )
        )
    return tuple(found)


def _messages(connection: sqlite3.Connection) -> tuple[_Message, ...]:
    found: list[_Message] = []
    for row in _rows(connection, _SELECT_MESSAGES):
        if len(row) != 7 or not isinstance(row[6], int):
            raise AssertionError("message row")
        found.append(
            _Message(
                _text(row[0]),
                _text(row[1]),
                _optional_text(row[2]),
                _text(row[3]),
                _text(row[4]),
                _text(row[5]),
                row[6],
            )
        )
    return tuple(found)


def _cursors(connection: sqlite3.Connection) -> tuple[_Cursor, ...]:
    found: list[_Cursor] = []
    for row in _rows(connection, _SELECT_CURSORS):
        if len(row) != 6 or not isinstance(row[4], int) or not isinstance(row[5], int):
            raise AssertionError("cursor row")
        found.append(
            _Cursor(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _optional_text(row[3]),
                row[4],
                row[5],
            )
        )
    return tuple(found)


def _match(connection: sqlite3.Connection, term: str) -> tuple[str, ...]:
    found: list[str] = []
    for row in _rows(connection, _MATCH, (term,)):
        if len(row) != 1:
            raise AssertionError("match row")
        found.append(_text(row[0]))
    return tuple(found)


def _connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    _ = connection.execute("PRAGMA foreign_keys = ON")
    if _cell(connection, "PRAGMA foreign_keys") != 1:
        connection.close()
        raise AssertionError("foreign keys")
    return connection


def _table_sql(connection: sqlite3.Connection, names: tuple[str, ...]) -> tuple[str, ...]:
    catalog = dict(_catalog(connection))
    return tuple(catalog[name] for name in names)


def _trigger_sql(connection: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for row in _rows(connection, _TRIGGERS):
        if len(row) != 2 or not isinstance(row[0], str) or not isinstance(row[1], str):
            raise AssertionError("trigger row")
        found.append((row[0], row[1]))
    return tuple(found)


def _application_tables(connection: sqlite3.Connection) -> tuple[str, ...]:
    return tuple(name for name, _sql in _catalog(connection) if name != "alembic_version")


def _columns(connection: sqlite3.Connection, table: str) -> tuple[_Column, ...]:
    _require_table(table)
    parsed: list[_Column] = []
    for row in _rows(connection, f"PRAGMA table_info('{table}')"):
        if len(row) < 6:
            raise AssertionError(table)
        name, type_name, notnull, default, pk = row[1], row[2], row[3], row[4], row[5]
        if (
            not isinstance(name, str)
            or not isinstance(type_name, str)
            or not isinstance(notnull, int)
            or not isinstance(pk, int)
            or not (default is None or isinstance(default, str))
        ):
            raise AssertionError(table)
        parsed.append(_Column(name, type_name, notnull, default, pk))
    return tuple(parsed)


def _primary_key(connection: sqlite3.Connection, table: str) -> tuple[str, ...]:
    ranked = sorted(
        (column.pk, column.name) for column in _columns(connection, table) if column.pk > 0
    )
    return tuple(name for _pk, name in ranked)


def _quoted_in(sql: str, column: str) -> tuple[str, ...]:
    compact = " ".join(sql.split())
    marker = f"{column} IN ("
    start = compact.find(marker)
    if start < 0:
        raise AssertionError(marker)
    start += len(marker)
    end = compact.find(")", start)
    if end < 0:
        raise AssertionError(column)
    found: list[str] = []
    for piece in compact[start:end].split(","):
        item = piece.strip()
        if len(item) < 2 or item[0] != "'" or item[-1] != "'":
            raise AssertionError(item)
        found.append(item[1:-1])
    return tuple(found)


def _foreign_keys(connection: sqlite3.Connection, table: str) -> tuple[_ForeignKey, ...]:
    _require_table(table)
    found: list[_ForeignKey] = []
    for row in _rows(connection, f"PRAGMA foreign_key_list('{table}')"):
        if len(row) < 7:
            raise AssertionError(table)
        refers_table, column, refers_column, on_delete = row[2], row[3], row[4], row[6]
        if (
            not isinstance(refers_table, str)
            or not isinstance(column, str)
            or not isinstance(refers_column, str)
            or not isinstance(on_delete, str)
        ):
            raise AssertionError(table)
        found.append(_ForeignKey(column, refers_table, refers_column, on_delete))
    found.sort(key=_foreign_key_column)
    return tuple(found)


def _foreign_key_column(item: _ForeignKey) -> str:
    return item.column


def _unique_keys(connection: sqlite3.Connection, table: str) -> tuple[tuple[str, ...], ...]:
    _require_table(table)
    found: list[tuple[str, ...]] = []
    for index in _rows(connection, f"PRAGMA index_list('{table}')"):
        if len(index) < 4 or index[2] != 1 or index[3] != "u":
            continue
        index_name = index[1]
        if not isinstance(index_name, str) or not index_name.isidentifier():
            raise AssertionError(index_name)
        ranked: list[tuple[int, str]] = []
        for info in _rows(connection, f"PRAGMA index_info('{index_name}')"):
            if len(info) < 3 or not isinstance(info[0], int) or not isinstance(info[2], str):
                raise AssertionError(index_name)
            ranked.append((info[0], info[2]))
        ranked.sort()
        found.append(tuple(name for _seq, name in ranked))
    return tuple(found)


def _strict(connection: sqlite3.Connection, table: str) -> int:
    _require_table(table)
    value = _cell(connection, "SELECT strict FROM pragma_table_list WHERE name = ?", (table,))
    if not isinstance(value, int):
        raise AssertionError(table)
    return value


def _table_kind(connection: sqlite3.Connection, table: str) -> str:
    _require_table(table)
    value = _cell(connection, "SELECT type FROM pragma_table_list WHERE name = ?", (table,))
    return _text(value)


def _revision_num(connection: sqlite3.Connection) -> str:
    rows = _rows(connection, "SELECT version_num FROM alembic_version")
    if len(rows) != 1 or len(rows[0]) != 1 or not isinstance(rows[0][0], str):
        raise AssertionError("revision")
    return rows[0][0]


def _count(connection: sqlite3.Connection, sql: str) -> int:
    value = _cell(connection, sql)
    if not isinstance(value, int):
        raise AssertionError(value)
    return value


def _require_table(table: str) -> None:
    if table not in _APPLICATION:
        raise AssertionError(table)


def _compact(sql: str) -> str:
    return " ".join(sql.split())


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise AssertionError(value)
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    return _text(value)


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int):
        raise AssertionError(value)
    return value


def _real(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise AssertionError(value)
    return float(value)


def _cell(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> object:
    row = _row(connection, sql, params)
    if row is None or len(row) == 0:
        raise AssertionError("missing row")
    return row[0]


def _row(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> tuple[object, ...] | None:
    return _cursor_row(connection.execute(sql, params))


def _rows(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> tuple[tuple[object, ...], ...]:
    cursor = connection.execute(sql, params)
    found: list[tuple[object, ...]] = []
    while True:
        item = _cursor_row(cursor)
        if item is None:
            return tuple(found)
        found.append(item)


def _cursor_row(cursor: sqlite3.Cursor) -> tuple[object, ...] | None:
    raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    if raw is None:
        return None
    if not _is_row(raw):
        raise AssertionError("expected row")
    return raw


def _catalog(connection: sqlite3.Connection) -> tuple[tuple[str, str], ...]:
    found: list[tuple[str, str]] = []
    for row in _rows(connection, _CATALOG):
        if len(row) != 2 or not isinstance(row[0], str):
            raise AssertionError("schema row")
        if row[0].startswith("search_cache_fts_"):
            continue
        if not isinstance(row[1], str):
            raise AssertionError(row[0])
        found.append((row[0], row[1]))
    return tuple(found)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
