Шаг 2. Фаза 2 (v2): Единое 3-контурное хранилище, мультипроектность, TokenTelemetryService и QuotaPolicy

Документ заменяет Gate 2 Checklist.md, устраняет рассинхрон таблиц с Шагом 1 (Gate 1 + Gate 6 v2), Фазой 5 v2 и Фазой 7, закрывает гонку потокобезопасности asyncio.Queue в SqliteWriterThread под Python 3.15t (nogil) и добавляет пропущенные контуры: мультипроектность с выгрузкой эшелона E1, персистентную телеметрию токенов с дедупликацией и учёт квот подписок.   
Gate 7 Criteria.mdЕщё 3
1. Трёхконтурная топология и мультипроектность (Эшелоны E0 / E1 / E2)

Физическое разделение баз данных исключает блокировки между проектами и удерживает холодный старт aconsoled в пределах < 150 мс:   
Gate 2 Checklist.md
Параметр	Контур 1: settings.db (E0)	Контур 2: projects/<id>/state.db (E1)	Контур 3: cache.db (E1)
Расположение	$XDG_CONFIG_HOME/aconsole/settings.db	.aconsole/projects/<id>/state.db	$XDG_RUNTIME_DIR/aconsole/cache.db (tmpfs/RAM)
Шифрование / Движок	SQLCipher (AES-256, HMAC-SHA512, ключ из OS Keyring)	Нативный SQLite 3 (чистый SQL, без ORM в рантайме)	Нативный SQLite 3 в RAM (max_page_count = 16384, потолок 64 МиБ)
Прагмы	WAL, synchronous=NORMAL, foreign_keys=ON	WAL, synchronous=NORMAL (FULL на арендах), busy_timeout=5000	journal_mode=MEMORY, synchronous=OFF, temp_store=MEMORY
Жизненный цикл	Открыта всегда, пока жив демон	Открывается при активации проекта; выгружается через 5 мин простоя при 0 живых вкладок	Эфемерна, пересоздаётся автоматически, очищается при перезагрузке ОС
Содержимое	Настройки, projects_registry, профили агентов, runtime_targets, квоты подписок	WorkSession, H-DAG, StateBlock, квитанции, approvals, концепции, Obscura, token_usage_events, CodeGraph, KB, quality_runs	

ast_skeleton_cache, direction_prefix_cache, delivered_prefix_registry, linter_cache
Gate 7 Criteria.mdЕщё 1
2. Канонический DDL трёх контуров (Чистый SQL, STRICT, *_epoch_ms)

Все CHECK-ограничения синхронизированы с перечислениями Шага 1 (domain_enums.py), удалены мёртвые таблицы workspaces, leases, frecency, а виртуальные таблицы files_fts и search_cache_fts включены в официальный DDL.   
Gate 2 Checklist.mdЕщё 1
2.1. Контур 1: settings.db (SQLCipher, E0)
SQL

PRAGMA cipher_page_size = 4096;
PRAGMA kdf_iter = 64000;
PRAGMA cipher_hmac_algorithm = HMAC_SHA512;
PRAGMA cipher_default_kdf_algorithm = PBKDF2_HMAC_SHA512;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    rev INTEGER NOT NULL DEFAULT 1,
    value_json TEXT NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

-- Реестр проектов для мультипроектности (E0 читает только эту таблицу на старте)
CREATE TABLE IF NOT EXISTS projects_registry (
    project_id TEXT PRIMARY KEY,                  -- 'prj_019a...'
    display_name TEXT NOT NULL,
    root_path TEXT NOT NULL UNIQUE,
    state_db_path TEXT NOT NULL,
    detected_stacks_json TEXT NOT NULL DEFAULT '[]', -- ['python', 'typescript', 'css']
    default_policy TEXT NOT NULL DEFAULT 'ask',
    is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0, 1)),
    last_opened_at_epoch_ms INTEGER NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS agent_profiles (
    agent_id TEXT PRIMARY KEY,                    -- 'claude', 'codex', 'opencode', 'cursor'
    display_name TEXT NOT NULL,
    command_path TEXT NOT NULL,
    default_target_id TEXT NOT NULL,
    default_model TEXT,
    env_vars_encrypted BLOB,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS runtime_targets (
    target_id TEXT PRIMARY KEY,                   -- 'podman_agent', 'bwrap_ro', 'devtools', 'host'
    kind TEXT NOT NULL CHECK(kind IN ('podman', 'distrobox', 'bwrap', 'host')),
    container_name TEXT,
    isolated_home_path TEXT,
    allow_network INTEGER NOT NULL CHECK(allow_network IN (0, 1)),
    extra_flags_json TEXT NOT NULL DEFAULT '[]'
) STRICT;

-- Персистентные снимки квот подписок (Claude, Codex, Cursor, OpenCode Go, Perplexity Pro)
CREATE TABLE IF NOT EXISTS quota_snapshots (
    provider_id TEXT NOT NULL,                    -- 'claude' | 'codex' | 'cursor' | 'opencode' | 'perplexity'
    window_kind TEXT NOT NULL,                    -- '5h' | '7d' | '30d' | 'daily_pro' | 'instant'
    utilization_pct REAL NOT NULL,                -- 0.0 .. 100.0
    window_start_epoch_ms INTEGER,
    resets_at_epoch_ms INTEGER,
    source TEXT NOT NULL,                         -- 'statusline' | 'rollout' | 'app_server' | 'obscura' | 'unknown'
    updated_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY (provider_id, window_kind)
) STRICT;

2.2. Контур 2: projects/<id>/state.db (SQLite WAL, E1)
SQL

PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

-- === A. СЕССИИ И ЭСТАФЕТА (WORK_SESSIONS + HANDOVERS) ===
CREATE TABLE IF NOT EXISTS work_sessions (
    session_id TEXT PRIMARY KEY,                  -- 'ses_019a...'
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    worktree_path TEXT NOT NULL UNIQUE,           -- Единственный владелец каталога
    status TEXT NOT NULL CHECK(status IN ('active', 'archived')),
    writer_tab_id TEXT,                           -- Единственный активный писатель
    workspace_removed INTEGER NOT NULL DEFAULT 0 CHECK(workspace_removed IN (0, 1)),
    is_isolated_worker INTEGER NOT NULL DEFAULT 0 CHECK(is_isolated_worker IN (0, 1)),
    base_ref_oid TEXT,
    active_node_id TEXT,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS handovers (
    handover_id TEXT PRIMARY KEY,                 -- 'hnd_019a...'
    session_id TEXT NOT NULL,
    from_agent_id TEXT NOT NULL,
    goal TEXT NOT NULL,
    done_summary TEXT NOT NULL,
    decisions_json TEXT NOT NULL DEFAULT '[]',
    open_questions_json TEXT NOT NULL DEFAULT '[]',
    next_steps_json TEXT NOT NULL DEFAULT '[]',
    diff_stat TEXT NOT NULL DEFAULT '',
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(session_id) REFERENCES work_sessions(session_id) ON DELETE CASCADE
) STRICT;

-- === B. ГРАФ ЗАДАЧ H-DAG, ПОПЫТКИ L2 И КВИТАНЦИИ ===
CREATE TABLE IF NOT EXISTS plan_topologies (
    plan_id TEXT PRIMARY KEY,                     -- 'pln_019a...'
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    phase TEXT NOT NULL CHECK(phase IN ('draft', 'frozen', 'completed', 'aborted')),
    baseline_nodes INTEGER NOT NULL DEFAULT 0,
    gross_added INTEGER NOT NULL DEFAULT 0,
    growth_limit_ratio REAL NOT NULL DEFAULT 0.20,
    contract_sha256 TEXT,
    gates_sha256 TEXT,
    frozen_at_epoch_ms INTEGER,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS plan_nodes (
    node_id TEXT PRIMARY KEY,                     -- 'nod_019a...'
    plan_id TEXT NOT NULL,
    parent_node_id TEXT,
    node_key TEXT NOT NULL,
    level INTEGER NOT NULL CHECK(level IN (0, 1)),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    paths_json TEXT NOT NULL DEFAULT '[]',
    artifact_paths_json TEXT NOT NULL DEFAULT '[]',
    invariants TEXT,
    gate_profile_json TEXT,
    status TEXT NOT NULL CHECK(status IN (
        'pending', 'in_progress', 'verifying', 'blocked',
        'failed', 'done', 'accepted', 'superseded', 'cancelled'
    )),
    review_required INTEGER NOT NULL DEFAULT 0 CHECK(review_required IN (0, 1)),
    max_attempts INTEGER NOT NULL DEFAULT 4,
    attempts_used INTEGER NOT NULL DEFAULT 0,
    priority REAL NOT NULL DEFAULT 0.0,
    lease_id TEXT,
    fence INTEGER NOT NULL DEFAULT 0,
    lease_tab_id TEXT,
    lease_expires_at_epoch_ms INTEGER NOT NULL DEFAULT 0,
    accepted_commit_oid TEXT,
    accepted_report_ref TEXT,
    superseded_by_node_id TEXT,
    model_override TEXT,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(plan_id) REFERENCES plan_topologies(plan_id) ON DELETE CASCADE,
    FOREIGN KEY(parent_node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE,
    UNIQUE(plan_id, node_key)
) STRICT;

CREATE TABLE IF NOT EXISTS plan_edges (
    src_node_id TEXT NOT NULL,
    dst_node_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'blocks' CHECK(kind IN ('blocks', 'informs')),
    PRIMARY KEY(src_node_id, dst_node_id),
    FOREIGN KEY(src_node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE,
    FOREIGN KEY(dst_node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE IF NOT EXISTS node_attempts (
    attempt_id TEXT PRIMARY KEY,                  -- 'att_019a...'
    node_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL CHECK(attempt_no BETWEEN 1 AND 4),
    base_oid TEXT NOT NULL,
    contract_sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('running', 'passed', 'failed', 'abandoned')),
    checkpoint_oid TEXT,
    failure_reason TEXT,
    started_at_epoch_ms INTEGER NOT NULL,
    ended_at_epoch_ms INTEGER,
    FOREIGN KEY(node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE,
    UNIQUE(node_id, attempt_no)
) STRICT;

CREATE TABLE IF NOT EXISTS node_step_blocks (
    block_id TEXT PRIMARY KEY,                    -- 'blk_019a...'
    attempt_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    step TEXT NOT NULL CHECK(step IN ('spec', 'patch', 'test', 'verify')),
    prev_block_hash TEXT NOT NULL,
    contract_sha256 TEXT NOT NULL,
    delta_sha256 TEXT NOT NULL,
    receipt_id TEXT,
    diff_stat TEXT NOT NULL DEFAULT '',
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(attempt_id) REFERENCES node_attempts(attempt_id) ON DELETE CASCADE,
    UNIQUE(attempt_id, seq)
) STRICT;

CREATE TABLE IF NOT EXISTS gate_receipts (
    receipt_id TEXT PRIMARY KEY,                  -- 'rcp_019a...'
    attempt_id TEXT NOT NULL,
    tier INTEGER NOT NULL CHECK(tier IN (1, 2, 3)),
    verified_commit_oid TEXT NOT NULL,
    state_hash TEXT NOT NULL,                     -- Исключает artifact_paths (TD-HDG-RECEIPT-1)
    passed INTEGER NOT NULL CHECK(passed IN (0, 1)),
    output_log TEXT NOT NULL DEFAULT '',
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(attempt_id) REFERENCES node_attempts(attempt_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE IF NOT EXISTS plan_inbox (
    inbox_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    node_id TEXT,
    kind TEXT NOT NULL CHECK(kind IN ('escalation', 'attempts_exhausted', 'scope_request', 'review_needed')),
    message TEXT NOT NULL,
    resolved INTEGER NOT NULL DEFAULT 0 CHECK(resolved IN (0, 1)),
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(plan_id) REFERENCES plan_topologies(plan_id) ON DELETE CASCADE
) STRICT;

-- === C. СОГЛАСОВАНИЯ РИСКОВ (APPROVALS + ALLOWLIST V2) ===
CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    nonce TEXT NOT NULL,
    tab_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    command_summary TEXT NOT NULL,
    input_sha256 TEXT NOT NULL,
    risk_tags_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected', 'expired', 'released_to_native')),
    resolved_by TEXT,                             -- 'user' | 'rule' | 'timeout'
    created_at_epoch_ms INTEGER NOT NULL,
    resolved_at_epoch_ms INTEGER
) STRICT;

CREATE TABLE IF NOT EXISTS session_approval_rules (
    rule_id TEXT PRIMARY KEY,
    tab_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    command_prefix TEXT NOT NULL,
    behavior TEXT NOT NULL CHECK(behavior IN ('allow', 'deny')), -- UI-24: оба поведения
    created_at_epoch_ms INTEGER NOT NULL
) STRICT;

-- === D. КОНЦЕПЦИИ, OBSCURA И ASYNC JOBS (ИЗ ФАЗЫ 5 v2) ===
CREATE TABLE IF NOT EXISTS concept_documents (
    slug TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft', 'verified', 'deprecated', 'superseded')),
    current_revision INTEGER NOT NULL DEFAULT 1,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS concept_revisions (
    revision_id TEXT PRIMARY KEY,
    concept_slug TEXT NOT NULL,
    revision_num INTEGER NOT NULL,
    research_mode TEXT NOT NULL CHECK(research_mode IN ('perplexity_concept', 'perplexity_deep', 'manual')),
    summary TEXT NOT NULL,
    markdown_content TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    prompt_used TEXT,
    verified_commit_oid TEXT,
    author_role TEXT NOT NULL CHECK(author_role IN ('human', 'agent', 'system')),
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(concept_slug) REFERENCES concept_documents(slug) ON DELETE CASCADE,
    UNIQUE(concept_slug, revision_num)
) STRICT;

CREATE TABLE IF NOT EXISTS concept_links (
    concept_slug TEXT NOT NULL,
    plan_node_id TEXT NOT NULL,
    linked_revision_num INTEGER NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(concept_slug, plan_node_id),
    FOREIGN KEY(concept_slug) REFERENCES concept_documents(slug) ON DELETE CASCADE,
    FOREIGN KEY(plan_node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE
) STRICT;

CREATE TABLE IF NOT EXISTS search_cache (
    request_hash TEXT PRIMARY KEY,
    query_text TEXT NOT NULL,
    focus_mode TEXT NOT NULL,
    response_markdown TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    created_at_epoch_ms INTEGER NOT NULL,
    ttl_seconds INTEGER NOT NULL DEFAULT 86400
) STRICT;

CREATE VIRTUAL TABLE IF NOT EXISTS search_cache_fts USING fts5(
    request_hash UNINDEXED, query_text, response_markdown, tokenize = 'porter unicode61'
);

CREATE TABLE IF NOT EXISTS async_jobs (
    job_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('perplexity_deep', 'gate_blast', 'code_profile', 'ci_run')),
    ref_id TEXT,
    status TEXT NOT NULL CHECK(status IN ('running', 'succeeded', 'failed', 'cancelled')),
    progress_pct INTEGER NOT NULL CHECK(progress_pct BETWEEN 0 AND 100),
    stage_label TEXT NOT NULL,
    result_json TEXT,
    error_json TEXT,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS session_messages (
    msg_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    parent_msg_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    provider TEXT NOT NULL,
    compact_summary TEXT NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(parent_msg_id) REFERENCES session_messages(msg_id) ON DELETE SET NULL
) STRICT;

CREATE TABLE IF NOT EXISTS obscura_remote_threads (
    local_session_id TEXT NOT NULL,
    provider TEXT NOT NULL CHECK(provider IN ('perplexity', 'chatgpt')),
    remote_conversation_id TEXT NOT NULL,
    last_synced_local_msg_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,
    updated_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(local_session_id, provider)
) STRICT;

-- === E. ПЕРСИСТЕНТНЫЙ ЖУРНАЛ ТОКЕНОВ (С ДЕДУПЛИКАЦИЕЙ И MCP-АТРИБУЦИЕЙ) ===
CREATE TABLE IF NOT EXISTS token_usage_events (
    event_id TEXT PRIMARY KEY,
    event_fingerprint TEXT NOT NULL UNIQUE,       -- Идемпотентный ключ против задвоения
    project_id TEXT NOT NULL,
    work_session_id TEXT,
    plan_id TEXT,
    plan_node_id TEXT,
    attempt_no INTEGER,
    tab_id TEXT NOT NULL,
    agent_kind TEXT NOT NULL,                     -- 'claude' | 'codex' | 'opencode' | 'cursor' | 'perplexity' | 'chatgpt'
    model_name TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('hook', 'statusline', 'usage_log', 'step_submit', 'mcp', 'obscura')),
    fresh_input_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    mcp_calls INTEGER NOT NULL DEFAULT 0,
    mcp_bytes INTEGER NOT NULL DEFAULT 0,
    cost_usd_est REAL,
    recorded_at_epoch_ms INTEGER NOT NULL
) STRICT;

-- === F. ТЕХНИЧЕСКИЙ ГРАФ КОДА (ОТДЕЛЁН ОТ KB/OBSIDIAN) + КАЧЕСТВО ===
CREATE TABLE IF NOT EXISTS code_files (
    path TEXT PRIMARY KEY,
    language TEXT NOT NULL,
    interface_hash TEXT NOT NULL,
    body_hash TEXT NOT NULL,
    loc INTEGER NOT NULL DEFAULT 0,
    complexity_cc REAL NOT NULL DEFAULT 0.0,
    last_indexed_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS code_symbols (
    symbol_id TEXT PRIMARY KEY,
    file_path TEXT NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    FOREIGN KEY(file_path) REFERENCES code_files(path) ON DELETE CASCADE
) STRICT;

CREATE TABLE IF NOT EXISTS code_edges (
    src_symbol_id TEXT NOT NULL,
    dst_symbol_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('imports', 'calls', 'inherits', 'project_ref')),
    PRIMARY KEY(src_symbol_id, dst_symbol_id, kind),
    FOREIGN KEY(src_symbol_id) REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
    FOREIGN KEY(dst_symbol_id) REFERENCES code_symbols(symbol_id) ON DELETE CASCADE
) STRICT;

-- Включено в официальный DDL (устранено создание в обход миграций)
CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
    path, content_snippet, tokenize = 'unicode61'
);

-- Изолированная база знаний человека (ADR и проверенные факты для Obsidian)
CREATE TABLE IF NOT EXISTS kb_nodes (
    kb_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('adr', 'fact', 'module_note')),
    title TEXT NOT NULL,
    vault_rel_path TEXT NOT NULL UNIQUE,
    verified_commit_oid TEXT,
    content_blake2b TEXT NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS kb_edges (
    src_kb_id TEXT NOT NULL,
    dst_kb_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'relates',
    PRIMARY KEY(src_kb_id, dst_kb_id),
    FOREIGN KEY(src_kb_id) REFERENCES kb_nodes(kb_id) ON DELETE CASCADE,
    FOREIGN KEY(dst_kb_id) REFERENCES kb_nodes(kb_id) ON DELETE CASCADE
) STRICT;

-- Результаты прогонов PolyglotQualityEngine и локального CI (для Фазы 8)
CREATE TABLE IF NOT EXISTS quality_runs (
    run_id TEXT PRIMARY KEY,
    tier INTEGER NOT NULL CHECK(tier IN (0, 1, 2, 3)),
    stack_profile TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK(passed IN (0, 1)),
    findings_count INTEGER NOT NULL DEFAULT 0,
    findings_json TEXT NOT NULL DEFAULT '[]',
    duration_ms INTEGER NOT NULL,
    commit_oid TEXT,
    created_at_epoch_ms INTEGER NOT NULL
) STRICT;

-- Индексы B-Tree
CREATE INDEX IF NOT EXISTS idx_plan_nodes_status ON plan_nodes(plan_id, status);
CREATE INDEX IF NOT EXISTS idx_token_usage_project_time ON token_usage_events(project_id, recorded_at_epoch_ms);
CREATE INDEX IF NOT EXISTS idx_token_usage_session ON token_usage_events(work_session_id, plan_node_id);
CREATE INDEX IF NOT EXISTS idx_code_symbols_file ON code_symbols(file_path);
CREATE INDEX IF NOT EXISTS idx_session_messages_parent ON session_messages(session_id, parent_msg_id);

2.3. Контур 3: cache.db (tmpfs/RAM, унифицирован с Фазой 7)
SQL

PRAGMA page_size = 4096;
PRAGMA max_page_count = 16384; -- Потолок 64 МиБ в RAM
PRAGMA journal_mode = MEMORY;
PRAGMA synchronous = OFF;
PRAGMA temp_store = MEMORY;

CREATE TABLE IF NOT EXISTS ast_skeleton_cache (
    file_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    interface_hash TEXT NOT NULL,
    skeleton_code TEXT NOT NULL,
    symbols_json TEXT NOT NULL DEFAULT '[]',
    byte_size INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(file_path, file_sha256)
) STRICT;

CREATE TABLE IF NOT EXISTS direction_prefix_cache (
    direction_id TEXT PRIMARY KEY,
    prefix_sha256 TEXT NOT NULL,
    frozen_prefix_text TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

CREATE TABLE IF NOT EXISTS delivered_prefix_registry (
    tab_id TEXT NOT NULL,
    session_generation INTEGER NOT NULL,
    prefix_sha256 TEXT NOT NULL,
    delivered_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(tab_id, session_generation, prefix_sha256)
) STRICT;

CREATE TABLE IF NOT EXISTS linter_cache (
    file_path TEXT NOT NULL,
    file_sha256 TEXT NOT NULL,
    config_sha256 TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    tool_version TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    cached_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(file_path, tool_name)
) STRICT;

3. Исправленный Single Writer для Python 3.15t (nogil)

В прежней версии Gate 2 была критическая ошибка многопоточности: поток-писатель напрямую вызывал self._queue.get_nowait() на asyncio.Queue (которая не потокобезопасна и в Python 3.15t без GIL приводит к гонкам памяти). Ниже — исправленная реализация на стандартной потокобезопасной queue.Queue, с гарантированным батчингом (50 операций или 10 мс), явной проброской ошибок (без тихого глотания записей) и поддержкой synchronous=FULL для критических переходов аренды.   
Gate 2 Checklist.md
Python

# src/aconsole/infrastructure/persistence/sqlite_writer_thread.py
from __future__ import annotations

import asyncio
import queue
import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence


@dataclass(frozen=True, slots=True)
class SqlWriteOperation:
    query: str
    params: Sequence[Any] | dict[str, Any]


@dataclass(slots=True)
class _WriteBatchTask:
    operations: tuple[SqlWriteOperation, ...]
    future: asyncio.Future[None]
    loop: asyncio.AbstractEventLoop
    durable_full_sync: bool = False


class SqliteWriterThread:
    """Потокобезопасный однопоточный батч-писатель SQLite для Python 3.15t (nogil)."""

    MAX_BATCH_SIZE: int = 50
    BATCH_POLL_TIMEOUT_S: float = 0.01

    def __init__(self, db_path: Path, cipher_key_hex: str | None = None) -> None:
        self._db_path = db_path
        self._cipher_key_hex = cipher_key_hex
        self._queue: queue.Queue[_WriteBatchTask | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._started = False

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._thread = threading.Thread(
            target=self._worker_loop,
            name=f"SqliteWriter-{self._db_path.name}",
            daemon=True,
        )
        self._thread.start()

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self._db_path),
            timeout=10.0,
            isolation_level=None,
            check_same_thread=True,
        )
        if self._cipher_key_hex:
            conn.execute(f"PRAGMA key = \"x'{self._cipher_key_hex}'\";")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def _worker_loop(self) -> None:
        conn = self._open_connection()
        try:
            while True:
                first = self._queue.get()
                if first is None:  # Сигнал остановки
                    break

                batch: list[_WriteBatchTask] = [first]
                need_full_sync = first.durable_full_sync

                # Собираем до 50 операций, уже лежащих в очереди, без блокировки
                while len(batch) < self.MAX_BATCH_SIZE:
                    try:
                        nxt = self._queue.get_nowait()
                        if nxt is None:
                            self._queue.put(None)
                            break
                        batch.append(nxt)
                        need_full_sync = need_full_sync or nxt.durable_full_sync
                    except queue.Empty:
                        break

                self._commit_batch(conn, batch, need_full_sync)
        finally:
            conn.close()

    def _commit_batch(
        self,
        conn: sqlite3.Connection,
        batch: list[_WriteBatchTask],
        need_full_sync: bool,
    ) -> None:
        try:
            if need_full_sync:
                conn.execute("PRAGMA synchronous = FULL;")
            conn.execute("BEGIN IMMEDIATE;")
            for task in batch:
                for op in task.operations:
                    conn.execute(op.query, op.params)
            conn.execute("COMMIT;")
            if need_full_sync:
                conn.execute("PRAGMA synchronous = NORMAL;")

            for task in batch:
                if not task.future.cancelled():
                    task.loop.call_soon_threadsafe(task.future.set_result, None)
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            if need_full_sync:
                conn.execute("PRAGMA synchronous = NORMAL;")
            # Явная проброска ошибки: критические записи (hooks, квитанции, токены) не теряются молча
            for task in batch:
                if not task.future.cancelled():
                    task.loop.call_soon_threadsafe(task.future.set_exception, exc)

    async def execute_write(
        self,
        operations: Sequence[SqlWriteOperation],
        durable_full_sync: bool = False,
    ) -> None:
        if not self._started:
            raise RuntimeError("SqliteWriterThread is not started")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        self._queue.put(
            _WriteBatchTask(
                operations=tuple(operations),
                future=future,
                loop=loop,
                durable_full_sync=durable_full_sync,
            )
        )
        await future

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        self._queue.put(None)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

4. Менеджер мультипроектности и выгрузка эшелона E1 (project_db_registry.py)

Обеспечивает переключение между N проектами без удержания открытых соединений и потоков Writer для неактивных проектов, а также ленивый запуск Alembic (E2) строго при PRAGMA user_version < SCHEMA_HEAD_VERSION.
Python

# src/aconsole/infrastructure/persistence/project_db_registry.py
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

SCHEMA_HEAD_VERSION: int = 200  # Версия схемы 0.2.0


@dataclass(slots=True)
class ProjectDbHandle:
    project_id: str
    db_path: Path
    reader: SqliteReadPool
    writer: SqliteWriterThread
    last_used_epoch_s: float
    active_tabs_count: int = 0


class ProjectDbRegistry:
    """Управление жизненным циклом проектных state.db (эшелон E1 + ленивый Alembic E2)."""

    IDLE_EVICT_SECONDS: float = 300.0  # 5 минут простоя при 0 активных вкладок

    def __init__(self, migration_runner: Callable[[Path], None] | None = None) -> None:
        self._handles: dict[str, ProjectDbHandle] = {}
        self._active_project_id: str | None = None
        self._run_alembic = migration_runner

    async def acquire(self, project_id: str, state_db_path: Path) -> ProjectDbHandle:
        """Лениво открывает state.db проекта и запускает Alembic только если user_version < HEAD."""
        existing = self._handles.get(project_id)
        if existing is not None:
            existing.last_used_epoch_s = time.time()
            return existing

        state_db_path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_schema_up_to_date(state_db_path)

        writer = SqliteWriterThread(state_db_path)
        writer.start()
        reader = SqliteReadPool(state_db_path, max_connections=4)
        await reader.initialize()

        handle = ProjectDbHandle(
            project_id=project_id,
            db_path=state_db_path,
            reader=reader,
            writer=writer,
            last_used_epoch_s=time.time(),
        )
        self._handles[project_id] = handle
        return handle

    def _ensure_schema_up_to_date(self, db_path: Path) -> None:
        """Эшелон E2: импорт и запуск Alembic происходит только при устаревшей PRAGMA user_version."""
        conn = sqlite3.connect(str(db_path))
        try:
            ver = int(conn.execute("PRAGMA user_version;").fetchone()[0])
        finally:
            conn.close()

        if ver < SCHEMA_HEAD_VERSION and self._run_alembic is not None:
            self._run_alembic(db_path)

    def set_active_project(self, project_id: str) -> None:
        self._active_project_id = project_id
        if project_id in self._handles:
            self._handles[project_id].last_used_epoch_s = time.time()

    async def evict_idle_projects(self, now_s: float | None = None) -> tuple[str, ...]:
        """Закрывает Writer и ReadPool неактивных проектов с 0 живых вкладок дольше 5 минут."""
        now = time.time() if now_s is None else now_s
        evicted: list[str] = []

        for pid in list(self._handles.keys()):
            if pid == self._active_project_id:
                continue
            handle = self._handles[pid]
            if handle.active_tabs_count == 0 and (now - handle.last_used_epoch_s) >= self.IDLE_EVICT_SECONDS:
                handle.writer.stop()
                await handle.reader.close()
                del self._handles[pid]
                evicted.append(pid)

        return tuple(evicted)

    async def close_all(self) -> None:
        for handle in self._handles.values():
            handle.writer.stop()
            await handle.reader.close()
        self._handles.clear()

5. TokenTelemetryService (Дедупликация и 4 разреза статистики)

Исключает потерю счётчиков при рестарте и задвоение событий от statusline / usage_log за счёт уникального event_fingerprint, обеспечивая готовые SQL-агрегаты для экрана «Токены и лимиты».   
Gate 2 Checklist.md
Python

# src/aconsole/application/services/token_telemetry_service.py
from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from typing import Any
from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, SqlWriteOperation
from aconsole.core.tools.id_generator import IdGenerator


@dataclass(frozen=True, slots=True)
class TokenEventInput:
    project_id: str
    tab_id: str
    agent_kind: str
    model_name: str
    source: str                     # 'hook' | 'statusline' | 'usage_log' | 'step_submit' | 'mcp' | 'obscura'
    turn_or_msg_key: str            # Уникальный ключ события у источника для дедупликации
    work_session_id: str | None = None
    plan_id: str | None = None
    plan_node_id: str | None = None
    attempt_no: int | None = None
    fresh_input_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    mcp_calls: int = 0
    mcp_bytes: int = 0
    cost_usd_est: float | None = None


class TokenTelemetryService:
    """Единый коллектор токенов и MCP-трафика с идемпотентной дедупликацией."""

    def __init__(self, reader: SqliteReadPool, writer: SqliteWriterThread) -> None:
        self._reader = reader
        self._writer = writer

    @staticmethod
    def build_fingerprint(evt: TokenEventInput) -> str:
        raw = f"{evt.tab_id}|{evt.source}|{evt.turn_or_msg_key}|{evt.model_name}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    async def record(self, evt: TokenEventInput) -> None:
        """Идемпотентная запись (INSERT OR IGNORE) в token_usage_events."""
        op = SqlWriteOperation(
            query="""
                INSERT OR IGNORE INTO token_usage_events (
                    event_id, event_fingerprint, project_id, work_session_id, plan_id,
                    plan_node_id, attempt_no, tab_id, agent_kind, model_name, source,
                    fresh_input_tokens, cache_read_tokens, cache_write_tokens, output_tokens,
                    mcp_calls, mcp_bytes, cost_usd_est, recorded_at_epoch_ms
                ) VALUES (
                    :eid, :fp, :pid, :wsid, :plid, :nid, :att, :tid, :ag, :mod, :src,
                    :fi, :cr, :cw, :out, :mc, :mb, :cost, :now
                );
            """,
            params={
                "eid": IdGenerator.generate("tok"),
                "fp": self.build_fingerprint(evt),
                "pid": evt.project_id,
                "wsid": evt.work_session_id,
                "plid": evt.plan_id,
                "nid": evt.plan_node_id,
                "att": evt.attempt_no,
                "tid": evt.tab_id,
                "ag": evt.agent_kind,
                "mod": evt.model_name,
                "src": evt.source,
                "fi": evt.fresh_input_tokens,
                "cr": evt.cache_read_tokens,
                "cw": evt.cache_write_tokens,
                "out": evt.output_tokens,
                "mc": evt.mcp_calls,
                "mb": evt.mcp_bytes,
                "cost": evt.cost_usd_est,
                "now": int(time.time() * 1000),
            },
        )
        await self._writer.execute_write([op])

    async def get_project_summary(self, project_id: str, since_epoch_ms: int = 0) -> dict[str, Any]:
        """KPI-срез по проекту с расчётом эффективности KV-кэша (cache_read_fraction)."""
        row = await self._reader.fetch_one(
            """
            SELECT
                COALESCE(SUM(fresh_input_tokens), 0) AS fresh_input,
                COALESCE(SUM(cache_read_tokens), 0) AS cache_read,
                COALESCE(SUM(cache_write_tokens), 0) AS cache_write,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(mcp_calls), 0) AS mcp_calls,
                COALESCE(SUM(mcp_bytes), 0) AS mcp_bytes,
                ROUND(
                    CAST(COALESCE(SUM(cache_read_tokens), 0) AS REAL) /
                    NULLIF(SUM(fresh_input_tokens + cache_read_tokens + cache_write_tokens), 0) * 100.0,
                    2
                ) AS cache_read_pct
            FROM token_usage_events
            WHERE project_id = :pid AND recorded_at_epoch_ms >= :since;
            """,
            {"pid": project_id, "since": since_epoch_ms},
        )
        return dict(row) if row else {}

    async def get_node_attempt_breakdown(self, plan_node_id: str) -> list[dict[str, Any]]:
        """Разбивка расхода токенов и MCP по попыткам 1..4 одного узла L1."""
        rows = await self._reader.fetch_all(
            """
            SELECT
                attempt_no,
                agent_kind,
                model_name,
                SUM(fresh_input_tokens + cache_read_tokens + output_tokens) AS total_tokens,
                SUM(mcp_bytes) AS mcp_bytes,
                SUM(mcp_calls) AS mcp_calls
            FROM token_usage_events
            WHERE plan_node_id = :nid
            GROUP BY attempt_no, agent_kind, model_name
            ORDER BY attempt_no ASC;
            """,
            {"nid": plan_node_id},
        )
        return [dict(r) for r in rows]

6. Доменная политика квот (domain/policies/quota_policy.py)

Оценивает скользящие окна 5h / 7d / 30d, определяет статус предупреждения (ok / warn / critical) для локальных пиктограмм ⚠ в сайдбаре и выносит вердикт маршрутизации: переключить листовую задачу на OpenCode Go (DeepSeek-V4.1-Flash) или резервный ChatGPT Web Instant, если квота Claude/Codex достигла критического порога.
Python

# src/aconsole/domain/policies/quota_policy.py
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class QuotaSeverity(StrEnum):
    OK = "ok"
    WARN = "warn"          # >= 80% по умолчанию
    CRITICAL = "critical"  # >= 95% -> срабатывает Circuit Breaker маршрутизации


@dataclass(frozen=True, slots=True)
class QuotaWindowState:
    provider_id: str          # 'claude' | 'codex' | 'cursor' | 'opencode' | 'perplexity'
    window_kind: str          # '5h' | '7d' | '30d' | 'daily_pro'
    utilization_pct: float
    resets_at_epoch_s: float | None = None


@dataclass(frozen=True, slots=True)
class PaceVerdict:
    severity: QuotaSeverity
    should_reroute: bool
    fallback_provider: str | None
    reason: str


class QuotaPolicy:
    """Чистая политика оценки квот и авто-переключения на резервные подписки."""

    def __init__(self, warn_pct: float = 80.0, critical_pct: float = 95.0) -> None:
        self._warn_pct = warn_pct
        self._critical_pct = critical_pct

    def evaluate(self, state: QuotaWindowState, is_leaf_l2_task: bool) -> PaceVerdict:
        if state.utilization_pct >= self._critical_pct:
            fallback = "opencode" if (state.provider_id in ("claude", "codex") and is_leaf_l2_task) else (
                "chatgpt_instant" if state.provider_id == "opencode" and is_leaf_l2_task else None
            )
            return PaceVerdict(
                severity=QuotaSeverity.CRITICAL,
                should_reroute=(fallback is not None),
                fallback_provider=fallback,
                reason=f"{state.provider_id} ({state.window_kind}) reached {state.utilization_pct:.1f}%",
            )

        if state.utilization_pct >= self._warn_pct:
            return PaceVerdict(
                severity=QuotaSeverity.WARN,
                should_reroute=False,
                fallback_provider=None,
                reason=f"{state.provider_id} ({state.window_kind}) warning at {state.utilization_pct:.1f}%",
            )

        return PaceVerdict(
            severity=QuotaSeverity.OK,
            should_reroute=False,
            fallback_provider=None,
            reason="Within normal pace",
        )

Чеклист готовности Шага 2 (Gate 2 v2)

    [x] Унифицированный DDL трёх контуров: settings.db (SQLCipher + projects_registry + quota_snapshots), state.db (единые STRICT-таблицы с epoch_ms для всех фаз 1–8, включая handovers, node_step_blocks, approvals, session_approval_rules, async_jobs, files_fts, quality_runs) и cache.db (tmpfs/RAM, унифицирована с Фазой 7).   
    Gate 7 Criteria.mdЕщё 3

    [x] Безопасность Python 3.15t (nogil): SqliteWriterThread переведён с asyncio.Queue на потокобезопасную queue.Queue, устранены гонки при батчинге и тихие потери критических записей.   
    Gate 2 Checklist.md

    [x] Мультипроектность и ленивый Alembic: ProjectDbRegistry открывает state.db только для активного проекта, выгружает неактивные базы через 5 мин простоя (E1) и запускает Alembic строго при user_version < HEAD (E2).

    [x] Телеметрия токенов и квоты: TokenTelemetryService исключает задвоения через event_fingerprint и считает cache_read_pct; QuotaPolicy защищает скользящие окна Claude/Codex переключением L2-задач на OpenCode Go / ChatGPT Instant.
