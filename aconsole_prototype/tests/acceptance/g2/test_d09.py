from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

from infrastructure.persistence.migrations.state import downgrade, upgrade

_PRIOR = (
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
_CREATED = (
    "code_edges",
    "code_files",
    "code_symbols",
    "files_fts",
    "kb_edges",
    "kb_nodes",
    "quality_runs",
)
_APPLICATION = tuple(sorted(_PRIOR + _CREATED))
_STRICT = tuple(name for name in _CREATED if name != "files_fts")
_MISSING_ROW = "FOREIGN KEY constraint failed"
_DUPLICATE_VAULT = "UNIQUE constraint failed: kb_nodes.vault_rel_path"
_BAD_EDGE_KIND = "CHECK constraint failed: kind IN ('imports', 'calls', 'inherits', 'project_ref')"
_BAD_NODE_KIND = "CHECK constraint failed: kind IN ('adr', 'fact', 'module_note')"
_BAD_TIER = "CHECK constraint failed: tier IN (0, 1, 2, 3)"
_BAD_PASSED = "CHECK constraint failed: passed IN (0, 1)"
_MAIN_PATH = "pkg/main.py"
_LEAF_PATH = "pkg/leaf.py"
_MAIN_SOURCE = "from . import leaf\nfrom .leaf import greet\n"
_MAIN_SNIPPET = _MAIN_SOURCE.splitlines()[0]
_LEAF_SOURCE = (
    "def greet(\n"
    "    name: str,\n"
    "    *, loud: bool = False,\n"
    ") -> str:\n"
    "    return name.upper() if loud else name\n"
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
        "WHERE concept_slug = ? ORDER BY revision_num, revision_id",
    )
)
_INSERT_CODE_FILE = " ".join(
    (
        "INSERT INTO code_files (",
        "path, language, interface_hash, body_hash, loc, complexity_cc,",
        "last_indexed_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CODE_FILES = " ".join(
    (
        "SELECT path, language, interface_hash, body_hash, loc, complexity_cc,",
        "last_indexed_epoch_ms FROM code_files ORDER BY path",
    )
)
_INSERT_CODE_SYMBOL = " ".join(
    (
        "INSERT INTO code_symbols (",
        "symbol_id, file_path, name, kind, line_start, line_end)",
        "VALUES (?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_CODE_SYMBOLS = " ".join(
    (
        "SELECT symbol_id, file_path, name, kind, line_start, line_end",
        "FROM code_symbols ORDER BY symbol_id",
    )
)
_INSERT_CODE_EDGE = " ".join(
    (
        "INSERT INTO code_edges (src_symbol_id, dst_symbol_id, kind)",
        "VALUES (?, ?, ?)",
    )
)
_SELECT_CODE_EDGES = " ".join(
    (
        "SELECT src_symbol_id, dst_symbol_id, kind FROM code_edges",
        "ORDER BY src_symbol_id, dst_symbol_id, kind",
    )
)
_INSERT_KB_NODE = " ".join(
    (
        "INSERT INTO kb_nodes (",
        "kb_id, kind, title, vault_rel_path, verified_commit_oid, content_blake2b,",
        "updated_at_epoch_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_KB_NODES = " ".join(
    (
        "SELECT kb_id, kind, title, vault_rel_path, verified_commit_oid,",
        "content_blake2b, updated_at_epoch_ms FROM kb_nodes ORDER BY kb_id",
    )
)
_INSERT_KB_EDGE = " ".join(("INSERT INTO kb_edges (src_kb_id, dst_kb_id, kind) VALUES (?, ?, ?)",))
_SELECT_KB_EDGES = " ".join(
    (
        "SELECT src_kb_id, dst_kb_id, kind FROM kb_edges",
        "ORDER BY src_kb_id, dst_kb_id",
    )
)
_INSERT_QUALITY = " ".join(
    (
        "INSERT INTO quality_runs (",
        "run_id, tier, stack_profile, passed, findings_count, findings_json,",
        "duration_ms, commit_oid, created_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_QUALITY = " ".join(
    (
        "SELECT run_id, tier, stack_profile, passed, findings_count, findings_json,",
        "duration_ms, commit_oid, created_at_epoch_ms",
        "FROM quality_runs ORDER BY run_id",
    )
)
_INSERT_FTS = "INSERT INTO files_fts (path, content_snippet) VALUES (?, ?)"
_MATCH = "SELECT path FROM files_fts WHERE files_fts MATCH ?"
_CATALOG = " ".join(
    (
        "SELECT name, sql FROM sqlite_master",
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%'",
        "ORDER BY name",
    )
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
    project_id="prj_d09",
    title="Index strategy",
    status="draft",
    current_revision=2,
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


_REV1 = _Revision(
    revision_id="rev-index-1",
    concept_slug=_CONCEPT.slug,
    revision_num=1,
    research_mode="manual",
    summary="First index",
    markdown_content="# First index",
    sources_json="[]",
    prompt_used=None,
    verified_commit_oid=None,
    author_role="human",
    created_at_epoch_ms=1_700_000_000_411,
)
_REV2 = _Revision(
    revision_id="rev-index-2",
    concept_slug=_CONCEPT.slug,
    revision_num=2,
    research_mode="perplexity_concept",
    summary="Second index",
    markdown_content="# Second index",
    sources_json='[{"url": "https://example.test/index"}]',
    prompt_used="index the graph",
    verified_commit_oid="oid-index-2",
    author_role="agent",
    created_at_epoch_ms=1_700_000_000_412,
)
_REVISIONS = (_REV1, _REV2)


@dataclass(frozen=True, slots=True)
class _CodeFile:
    path: str
    language: str
    interface_hash: str
    body_hash: str
    loc: int
    complexity_cc: float
    last_indexed_epoch_ms: int


_MAIN_FILE = _CodeFile(
    path=_MAIN_PATH,
    language="python",
    interface_hash="interface-main",
    body_hash="body-main",
    loc=2,
    complexity_cc=0.0,
    last_indexed_epoch_ms=1_700_000_000_501,
)
_LEAF_FILE = _CodeFile(
    path=_LEAF_PATH,
    language="python",
    interface_hash="interface-leaf",
    body_hash="body-leaf",
    loc=5,
    complexity_cc=1.0,
    last_indexed_epoch_ms=1_700_000_000_502,
)
_FILES = (_LEAF_FILE, _MAIN_FILE)


@dataclass(frozen=True, slots=True)
class _CodeSymbol:
    symbol_id: str
    file_path: str
    name: str
    kind: str
    line_start: int
    line_end: int


_IMPORT_SYMBOL = _CodeSymbol(
    symbol_id="py:main:import:greet",
    file_path=_MAIN_PATH,
    name="greet",
    kind="import",
    line_start=2,
    line_end=2,
)
_LEAF_SYMBOL = _CodeSymbol(
    symbol_id="py:leaf:greet",
    file_path=_LEAF_PATH,
    name="greet",
    kind="function",
    line_start=1,
    line_end=5,
)
_SYMBOLS = (_LEAF_SYMBOL, _IMPORT_SYMBOL)


@dataclass(frozen=True, slots=True)
class _CodeEdge:
    src_symbol_id: str
    dst_symbol_id: str
    kind: str


_EDGE = _CodeEdge(_IMPORT_SYMBOL.symbol_id, _LEAF_SYMBOL.symbol_id, "imports")
_MISSING_EDGE = _CodeEdge(_IMPORT_SYMBOL.symbol_id, "py:missing:greet", "imports")
_BAD_EDGE = _CodeEdge(_IMPORT_SYMBOL.symbol_id, _LEAF_SYMBOL.symbol_id, "extends")


@dataclass(frozen=True, slots=True)
class _KbNode:
    kb_id: str
    kind: str
    title: str
    vault_rel_path: str
    verified_commit_oid: str | None
    content_blake2b: str
    updated_at_epoch_ms: int


_KB_ADR = _KbNode(
    kb_id="kb:adr:1",
    kind="adr",
    title="Index ADR",
    vault_rel_path="adr/index.md",
    verified_commit_oid=None,
    content_blake2b="blake-adr",
    updated_at_epoch_ms=1_700_000_000_601,
)
_KB_FACT = _KbNode(
    kb_id="kb:fact:1",
    kind="fact",
    title="Index fact",
    vault_rel_path="facts/index.md",
    verified_commit_oid="oid-fact",
    content_blake2b="blake-fact",
    updated_at_epoch_ms=1_700_000_000_602,
)
_KB_NODES = (_KB_ADR, _KB_FACT)
_DUPLICATE_VAULT_NODE = _KbNode(
    kb_id="kb:adr:2",
    kind="module_note",
    title="Duplicate ADR",
    vault_rel_path=_KB_ADR.vault_rel_path,
    verified_commit_oid=None,
    content_blake2b="blake-duplicate",
    updated_at_epoch_ms=1_700_000_000_603,
)
_BAD_KIND_NODE = _KbNode(
    kb_id="kb:runbook:1",
    kind="runbook",
    title="Unsupported note",
    vault_rel_path="notes/runbook.md",
    verified_commit_oid=None,
    content_blake2b="blake-runbook",
    updated_at_epoch_ms=1_700_000_000_604,
)


@dataclass(frozen=True, slots=True)
class _KbEdge:
    src_kb_id: str
    dst_kb_id: str
    kind: str


_KB_EDGE = _KbEdge(_KB_ADR.kb_id, _KB_FACT.kb_id, "relates")
_CROSS_GRAPH_EDGE = _KbEdge(_KB_ADR.kb_id, _IMPORT_SYMBOL.symbol_id, "relates")


@dataclass(frozen=True, slots=True)
class _QualityRun:
    run_id: str
    tier: int
    stack_profile: str
    passed: int
    findings_count: int
    findings_json: str
    duration_ms: int
    commit_oid: str | None
    created_at_epoch_ms: int


_QUALITY = _QualityRun(
    run_id="run-tier-3",
    tier=3,
    stack_profile="python",
    passed=1,
    findings_count=0,
    findings_json="[]",
    duration_ms=1_250,
    commit_oid="oid-quality",
    created_at_epoch_ms=1_700_000_000_701,
)
_BAD_TIER_RUN = _QualityRun(
    run_id="run-tier-4",
    tier=4,
    stack_profile="python",
    passed=1,
    findings_count=0,
    findings_json="[]",
    duration_ms=1_250,
    commit_oid=None,
    created_at_epoch_ms=1_700_000_000_702,
)
_BAD_PASSED_RUN = _QualityRun(
    run_id="run-bad-passed",
    tier=3,
    stack_profile="python",
    passed=2,
    findings_count=0,
    findings_json="[]",
    duration_ms=1_250,
    commit_oid=None,
    created_at_epoch_ms=1_700_000_000_703,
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


_CODE_FILE_COLUMNS = (
    _Column("path", "TEXT", 1, None, 1),
    _Column("language", "TEXT", 1, None, 0),
    _Column("interface_hash", "TEXT", 1, None, 0),
    _Column("body_hash", "TEXT", 1, None, 0),
    _Column("loc", "INTEGER", 1, "0", 0),
    _Column("complexity_cc", "REAL", 1, "0.0", 0),
    _Column("last_indexed_epoch_ms", "INTEGER", 1, None, 0),
)
_CODE_SYMBOL_COLUMNS = (
    _Column("symbol_id", "TEXT", 1, None, 1),
    _Column("file_path", "TEXT", 1, None, 0),
    _Column("name", "TEXT", 1, None, 0),
    _Column("kind", "TEXT", 1, None, 0),
    _Column("line_start", "INTEGER", 1, None, 0),
    _Column("line_end", "INTEGER", 1, None, 0),
)
_CODE_EDGE_COLUMNS = (
    _Column("src_symbol_id", "TEXT", 1, None, 1),
    _Column("dst_symbol_id", "TEXT", 1, None, 2),
    _Column("kind", "TEXT", 1, None, 3),
)
_KB_NODE_COLUMNS = (
    _Column("kb_id", "TEXT", 1, None, 1),
    _Column("kind", "TEXT", 1, None, 0),
    _Column("title", "TEXT", 1, None, 0),
    _Column("vault_rel_path", "TEXT", 1, None, 0),
    _Column("verified_commit_oid", "TEXT", 0, None, 0),
    _Column("content_blake2b", "TEXT", 1, None, 0),
    _Column("updated_at_epoch_ms", "INTEGER", 1, None, 0),
)
_KB_EDGE_COLUMNS = (
    _Column("src_kb_id", "TEXT", 1, None, 1),
    _Column("dst_kb_id", "TEXT", 1, None, 2),
    _Column("kind", "TEXT", 1, "'relates'", 0),
)
_QUALITY_COLUMNS = (
    _Column("run_id", "TEXT", 1, None, 1),
    _Column("tier", "INTEGER", 1, None, 0),
    _Column("stack_profile", "TEXT", 1, None, 0),
    _Column("passed", "INTEGER", 1, None, 0),
    _Column("findings_count", "INTEGER", 1, "0", 0),
    _Column("findings_json", "TEXT", 1, "'[]'", 0),
    _Column("duration_ms", "INTEGER", 1, None, 0),
    _Column("commit_oid", "TEXT", 0, None, 0),
    _Column("created_at_epoch_ms", "INTEGER", 1, None, 0),
)
_CODE_SYMBOL_FK = (_ForeignKey("file_path", "code_files", "path", "CASCADE"),)
_CODE_EDGE_FK = (
    _ForeignKey("dst_symbol_id", "code_symbols", "symbol_id", "CASCADE"),
    _ForeignKey("src_symbol_id", "code_symbols", "symbol_id", "CASCADE"),
)
_KB_EDGE_FK = (
    _ForeignKey("dst_kb_id", "kb_nodes", "kb_id", "CASCADE"),
    _ForeignKey("src_kb_id", "kb_nodes", "kb_id", "CASCADE"),
)


def test_revision_0005_keeps_concepts_and_scopes_graphs(tmp_path: Path) -> None:
    database = tmp_path / "state.db"
    upgrade(database, "0004")
    connection = _connect(database)
    try:
        _insert_concept(connection, _CONCEPT)
        for revision in _REVISIONS:
            _insert_revision(connection, revision)
        connection.commit()
        before_concept = _concept(connection)
        before_revisions = _revisions(connection)
        assert before_concept == _CONCEPT
        assert before_revisions == _REVISIONS
        assert _revision_num(connection) == "0004"
        assert _foreign_key_check(connection) == ()
        prior_sql = _table_sql(connection, _PRIOR)
        assert "code_files" not in dict(_catalog(connection))
    finally:
        connection.close()

    upgrade(database, "0005")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0005"
        assert _application_tables(connection) == _APPLICATION
        assert _table_sql(connection, _PRIOR) == prior_sql
        assert _concept(connection) == before_concept
        assert _revisions(connection) == before_revisions
        _assert_schema(connection)
        kept_sql = _table_sql(connection, _CREATED)
        assert _foreign_key_check(connection) == ()

        for row in _FILES:
            _insert_code_file(connection, row)
        for row in _SYMBOLS:
            _insert_code_symbol(connection, row)
        _insert_code_edge(connection, _EDGE)
        connection.commit()
        assert _code_files(connection) == _FILES
        assert _code_symbols(connection) == _SYMBOLS
        assert _code_edges(connection) == (_EDGE,)
        assert _foreign_key_check(connection) == ()

        _expect_error(
            connection,
            lambda: _insert_code_edge(connection, _MISSING_EDGE),
            _MISSING_ROW,
        )
        _expect_error(
            connection,
            lambda: _insert_code_edge(connection, _BAD_EDGE),
            _BAD_EDGE_KIND,
        )
        assert _code_edges(connection) == (_EDGE,)

        _ = connection.execute("DELETE FROM code_files WHERE path = ?", (_LEAF_PATH,))
        connection.commit()
        assert _code_files(connection) == (_MAIN_FILE,)
        assert _code_symbols(connection) == (_IMPORT_SYMBOL,)
        assert _code_edges(connection) == ()
        assert _foreign_key_check(connection) == ()

        for row in _KB_NODES:
            _insert_kb_node(connection, row)
        _insert_kb_edge(connection, _KB_EDGE)
        connection.commit()
        assert _kb_nodes(connection) == _KB_NODES
        assert _kb_edges(connection) == (_KB_EDGE,)
        assert _foreign_key_check(connection) == ()

        _expect_error(
            connection,
            lambda: _insert_kb_node(connection, _DUPLICATE_VAULT_NODE),
            _DUPLICATE_VAULT,
        )
        _expect_error(
            connection,
            lambda: _insert_kb_node(connection, _BAD_KIND_NODE),
            _BAD_NODE_KIND,
        )
        _expect_error(
            connection,
            lambda: _insert_kb_edge(connection, _CROSS_GRAPH_EDGE),
            _MISSING_ROW,
        )
        assert _kb_nodes(connection) == _KB_NODES
        assert _kb_edges(connection) == (_KB_EDGE,)

        _insert_quality(connection, _QUALITY)
        connection.commit()
        assert _quality(connection) == (_QUALITY,)
        _expect_error(
            connection,
            lambda: _insert_quality(connection, _BAD_TIER_RUN),
            _BAD_TIER,
        )
        _expect_error(
            connection,
            lambda: _insert_quality(connection, _BAD_PASSED_RUN),
            _BAD_PASSED,
        )
        assert _quality(connection) == (_QUALITY,)

        assert _match(connection, "greet") == ()
        _insert_fts(connection, _MAIN_PATH, _MAIN_SNIPPET)
        _insert_fts(connection, _LEAF_PATH, _LEAF_SOURCE)
        connection.commit()
        assert _match(connection, "greet") == (_LEAF_PATH,)
        assert _match(connection, "import") == (_MAIN_PATH,)
        assert _count(connection, "SELECT COUNT(*) FROM files_fts") == 2
        assert _index_columns(connection, "idx_code_symbols_file") == ("file_path",)
        assert _foreign_key_check(connection) == ()
        assert _concept(connection) == before_concept
        assert _revisions(connection) == before_revisions
    finally:
        connection.close()

    upgrade(database, "0005")

    connection = _connect(database)
    try:
        assert _revision_num(connection) == "0005"
        assert _table_sql(connection, _CREATED) == kept_sql
        assert _concept(connection) == before_concept
        assert _revisions(connection) == before_revisions
        assert _code_files(connection) == (_MAIN_FILE,)
        assert _code_symbols(connection) == (_IMPORT_SYMBOL,)
        assert _code_edges(connection) == ()
        assert _kb_nodes(connection) == _KB_NODES
        assert _kb_edges(connection) == (_KB_EDGE,)
        assert _quality(connection) == (_QUALITY,)
        assert _match(connection, "greet") == (_LEAF_PATH,)
        assert _foreign_key_check(connection) == ()
    finally:
        connection.close()

    downgraded = tmp_path / "downgraded.db"
    _copy_database(database, downgraded)
    downgrade(downgraded, "0004")

    connection = _connect(downgraded)
    try:
        assert _revision_num(connection) == "0004"
        assert _application_tables(connection) == _PRIOR
        catalog = dict(_catalog(connection))
        for name in _CREATED:
            assert name not in catalog
        assert _concept(connection) == before_concept
        assert _revisions(connection) == before_revisions
        assert _foreign_key_check(connection) == ()
    finally:
        connection.close()


def _assert_schema(connection: sqlite3.Connection) -> None:
    sql = dict(_catalog(connection))
    for name in _STRICT:
        assert "STRICT" in sql[name]
        assert _strict(connection, name) == 1
        assert _table_kind(connection, name) == "table"
    assert _strict(connection, "files_fts") == 0
    assert _table_kind(connection, "files_fts") == "virtual"
    fts_sql = _compact(sql["files_fts"])
    assert "fts5" in fts_sql
    assert "path" in fts_sql
    assert "content_snippet" in fts_sql
    assert "unicode61" in fts_sql
    assert _columns(connection, "code_files") == _CODE_FILE_COLUMNS
    assert _columns(connection, "code_symbols") == _CODE_SYMBOL_COLUMNS
    assert _columns(connection, "code_edges") == _CODE_EDGE_COLUMNS
    assert _columns(connection, "kb_nodes") == _KB_NODE_COLUMNS
    assert _columns(connection, "kb_edges") == _KB_EDGE_COLUMNS
    assert _columns(connection, "quality_runs") == _QUALITY_COLUMNS
    assert tuple(column.name for column in _columns(connection, "files_fts")) == (
        "path",
        "content_snippet",
    )
    assert _quoted_in(sql["code_edges"], "kind") == (
        "imports",
        "calls",
        "inherits",
        "project_ref",
    )
    assert _quoted_in(sql["kb_nodes"], "kind") == ("adr", "fact", "module_note")
    quality_sql = _compact(sql["quality_runs"])
    assert "tier IN (0, 1, 2, 3)" in quality_sql
    assert "passed IN (0, 1)" in quality_sql
    assert _primary_key(connection, "code_files") == ("path",)
    assert _primary_key(connection, "code_symbols") == ("symbol_id",)
    assert _primary_key(connection, "code_edges") == (
        "src_symbol_id",
        "dst_symbol_id",
        "kind",
    )
    assert _primary_key(connection, "kb_nodes") == ("kb_id",)
    assert _primary_key(connection, "kb_edges") == ("src_kb_id", "dst_kb_id")
    assert _primary_key(connection, "quality_runs") == ("run_id",)
    assert _unique_keys(connection, "code_files") == ()
    assert _unique_keys(connection, "code_symbols") == ()
    assert _unique_keys(connection, "code_edges") == ()
    assert _unique_keys(connection, "kb_nodes") == (("vault_rel_path",),)
    assert _unique_keys(connection, "kb_edges") == ()
    assert _unique_keys(connection, "quality_runs") == ()
    assert _foreign_keys(connection, "code_files") == ()
    assert _foreign_keys(connection, "code_symbols") == _CODE_SYMBOL_FK
    assert _foreign_keys(connection, "code_edges") == _CODE_EDGE_FK
    assert _foreign_keys(connection, "kb_nodes") == ()
    assert _foreign_keys(connection, "kb_edges") == _KB_EDGE_FK
    assert _foreign_keys(connection, "quality_runs") == ()
    assert _index_columns(connection, "idx_code_symbols_file") == ("file_path",)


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


def _insert_code_file(connection: sqlite3.Connection, row: _CodeFile) -> None:
    _ = connection.execute(
        _INSERT_CODE_FILE,
        (
            row.path,
            row.language,
            row.interface_hash,
            row.body_hash,
            row.loc,
            row.complexity_cc,
            row.last_indexed_epoch_ms,
        ),
    )


def _insert_code_symbol(connection: sqlite3.Connection, row: _CodeSymbol) -> None:
    _ = connection.execute(
        _INSERT_CODE_SYMBOL,
        (
            row.symbol_id,
            row.file_path,
            row.name,
            row.kind,
            row.line_start,
            row.line_end,
        ),
    )


def _insert_code_edge(connection: sqlite3.Connection, row: _CodeEdge) -> None:
    _ = connection.execute(
        _INSERT_CODE_EDGE,
        (row.src_symbol_id, row.dst_symbol_id, row.kind),
    )


def _insert_kb_node(connection: sqlite3.Connection, row: _KbNode) -> None:
    _ = connection.execute(
        _INSERT_KB_NODE,
        (
            row.kb_id,
            row.kind,
            row.title,
            row.vault_rel_path,
            row.verified_commit_oid,
            row.content_blake2b,
            row.updated_at_epoch_ms,
        ),
    )


def _insert_kb_edge(connection: sqlite3.Connection, row: _KbEdge) -> None:
    _ = connection.execute(
        _INSERT_KB_EDGE,
        (row.src_kb_id, row.dst_kb_id, row.kind),
    )


def _insert_quality(connection: sqlite3.Connection, row: _QualityRun) -> None:
    _ = connection.execute(
        _INSERT_QUALITY,
        (
            row.run_id,
            row.tier,
            row.stack_profile,
            row.passed,
            row.findings_count,
            row.findings_json,
            row.duration_ms,
            row.commit_oid,
            row.created_at_epoch_ms,
        ),
    )


def _insert_fts(connection: sqlite3.Connection, path: str, content_snippet: str) -> None:
    _ = connection.execute(_INSERT_FTS, (path, content_snippet))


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
    for row in _rows(connection, _SELECT_REVISIONS, (_CONCEPT.slug,)):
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


def _code_files(connection: sqlite3.Connection) -> tuple[_CodeFile, ...]:
    found: list[_CodeFile] = []
    for row in _rows(connection, _SELECT_CODE_FILES):
        if len(row) != 7 or not isinstance(row[4], int) or not isinstance(row[6], int):
            raise AssertionError("code file row")
        found.append(
            _CodeFile(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _text(row[3]),
                row[4],
                _real(row[5]),
                row[6],
            )
        )
    return tuple(found)


def _code_symbols(connection: sqlite3.Connection) -> tuple[_CodeSymbol, ...]:
    found: list[_CodeSymbol] = []
    for row in _rows(connection, _SELECT_CODE_SYMBOLS):
        if len(row) != 6 or not isinstance(row[4], int) or not isinstance(row[5], int):
            raise AssertionError("code symbol row")
        found.append(
            _CodeSymbol(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _text(row[3]),
                row[4],
                row[5],
            )
        )
    return tuple(found)


def _code_edges(connection: sqlite3.Connection) -> tuple[_CodeEdge, ...]:
    found: list[_CodeEdge] = []
    for row in _rows(connection, _SELECT_CODE_EDGES):
        if len(row) != 3:
            raise AssertionError("code edge row")
        found.append(_CodeEdge(_text(row[0]), _text(row[1]), _text(row[2])))
    return tuple(found)


def _kb_nodes(connection: sqlite3.Connection) -> tuple[_KbNode, ...]:
    found: list[_KbNode] = []
    for row in _rows(connection, _SELECT_KB_NODES):
        if len(row) != 7 or not isinstance(row[6], int):
            raise AssertionError("kb node row")
        found.append(
            _KbNode(
                _text(row[0]),
                _text(row[1]),
                _text(row[2]),
                _text(row[3]),
                _optional_text(row[4]),
                _text(row[5]),
                row[6],
            )
        )
    return tuple(found)


def _kb_edges(connection: sqlite3.Connection) -> tuple[_KbEdge, ...]:
    found: list[_KbEdge] = []
    for row in _rows(connection, _SELECT_KB_EDGES):
        if len(row) != 3:
            raise AssertionError("kb edge row")
        found.append(_KbEdge(_text(row[0]), _text(row[1]), _text(row[2])))
    return tuple(found)


def _quality(connection: sqlite3.Connection) -> tuple[_QualityRun, ...]:
    found: list[_QualityRun] = []
    for row in _rows(connection, _SELECT_QUALITY):
        if len(row) != 9:
            raise AssertionError("quality row")
        tier, passed, count, duration, created_at = row[1], row[3], row[4], row[6], row[8]
        if (
            not isinstance(tier, int)
            or not isinstance(passed, int)
            or not isinstance(count, int)
            or not isinstance(duration, int)
            or not isinstance(created_at, int)
        ):
            raise AssertionError("quality values")
        found.append(
            _QualityRun(
                _text(row[0]),
                tier,
                _text(row[2]),
                passed,
                count,
                _text(row[5]),
                duration,
                _optional_text(row[7]),
                created_at,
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


def _foreign_key_check(connection: sqlite3.Connection) -> tuple[tuple[object, ...], ...]:
    return _rows(connection, "PRAGMA foreign_key_check")


def _copy_database(source: Path, target: Path) -> None:
    source_connection = sqlite3.connect(source)
    target_connection = sqlite3.connect(target)
    try:
        source_connection.backup(target_connection)
    finally:
        target_connection.close()
        source_connection.close()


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


def _index_columns(connection: sqlite3.Connection, index_name: str) -> tuple[str, ...]:
    if not index_name.isidentifier():
        raise AssertionError(index_name)
    ranked: list[tuple[int, str]] = []
    for row in _rows(connection, f"PRAGMA index_info('{index_name}')"):
        if len(row) < 3 or not isinstance(row[0], int) or not isinstance(row[2], str):
            raise AssertionError(index_name)
        ranked.append((row[0], row[2]))
    ranked.sort()
    return tuple(name for _seq, name in ranked)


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


def _count(
    connection: sqlite3.Connection,
    sql: str,
    params: tuple[object, ...] = (),
) -> int:
    value = _cell(connection, sql, params)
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
        if row[0].startswith(("search_cache_fts_", "files_fts_")):
            continue
        if not isinstance(row[1], str):
            raise AssertionError(row[0])
        found.append((row[0], row[1]))
    return tuple(found)


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
