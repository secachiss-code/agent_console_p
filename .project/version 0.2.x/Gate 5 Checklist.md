Фаза 5 (v2). Локальный мост подписок Obscura (Perplexity Pro + ChatGPT Web Instant), роутинг с OpenCode Go и контур концепций

Документ заменяет предыдущие редакции Gate 5 Checklist.md и Note Gate Perplexity (ChatGPT Instant).md, устраняя конфликты DDL, кодов ошибок AIP-193 и потокобезопасности с Gate 0 и Gate 2, а также добавляя полноценный слой человекоподобной эмуляции и маршрутизацию под подписку OpenCode Go.   
Gate 5 Checklist.mdЕщё 3
1. Архитектурная модель и матрица подписок ($0 API)

Система работает без платных pay-as-you-go API-балансов, распределяя нагрузку H-DAG между четырьмя плоскими подписками:   
Gate 5 Checklist.mdЕщё 1
Уровень / Задача	Подписка и модель	Роль в AConsole 0.2.x	Канал подключения
L0 → L1 (Архитектура и сложный код)	Claude Pro ($20) + Codex Plus ($20)	Проектирование графа контрактов L1, рефакторинг на 4+ файлов, расследование гонок и сложный дебаг	Нативный CLI в PTY + HTTP hooks / statusline / rollout + Lean MCP
L2 (Основной параллельный конвейер)	OpenCode Go (DeepSeek-V4.1-Flash)	Массовая реализация листовых узлов L1 по контракту, юнит-тесты, миграции, парсинг логов	opencode serve + attach в PTY + SSE /event + Lean MCP (OPENCODE_CONFIG_CONTENT)
Phase 5 (Research & Concept Loop)	Perplexity Pro (через Obscura)	Поиск архитектурных паттернов (concept) и фоновый аудит (deep_research) с фиксацией в реестре концепций	Локальный WS-мост Obscura (MV3) + 2-уровневый кэш (search_cache + FTS5)
Second Opinion и резерв L2	ChatGPT Web Instant (GPT-6 Sol, входит в Codex Plus)	Бесплатное независимое ревью диффов (review_diff) до gate_blast и аварийный воркер при исчерпании квот	

Локальный WS-мост Obscura (MV3) + HumanPacer + CircuitBreaker
Gate 5 Checklist.mdЕщё 1
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 AConsole 0.2.x (aconsoled)                                     │
│                                                                                                │
│  [ Lean MCP (/mcp) ]              [ H-DAG & Quality ]            [ Storage: state.db (WAL) ]  │
│  • research_query / status        • ContextCompiler (step_begin) • SqliteWriterThread (1 нить) │
│  • concept_list / get / save      • OpenCode Go L2 Fan-Out       • SqliteReadPool (query_only) │
│  • review_diff (Second Opinion)   • CircuitBreaker (Instant->Go) • search_cache + FTS5         │
└───────────────────────────────┬──────────────────────────────────────────┬─────────────────────┘
                                │                                          │
                                ▼                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│                       Obscura Core Service (Infrastructure Layer)                              │
│  • SecretRedactor (Fail-Closed: quoted/unquoted + локальный .env)                              │
│  • HumanPacer (лог-нормальные паузы, ротация тредов каждые 4–6 ходов, Quiet Hours, <= 40K tok) │
│  • CrossProviderDeltaSync (Recursive CTE по session_messages и obscura_remote_threads)         │
│  • ObscuraBridgeDispatcher (FIFO-лок на провайдера, WS JSON-RPC 2.0, 127.0.0.1:8765)           │
└───────────────────────────────────────────────┬────────────────────────────────────────────────┘
                                                │ ws://127.0.0.1:8765/ws/bridge?token=...
                                                ▼
┌────────────────────────────────────────────────────────────────────────────────────────────────┐
│                     Основной браузер пользователя (MV3 Extension)                              │
│  [ Service Worker (background.js) ]                                                            │
│   • Инициатор WS, bridge.ping каждые 20 с (Keep-Alive), pinned + autoDiscardable: false        │
│                                                                                                │
│  [ Isolated Bridge (content_bridge.js) ] ◄── postMessage(nonce) ──► [ MAIN (page_driver.js) ]  │
│   • Маршрутизация чанков в SW                                       • HumanInputSimulator      │
│   • Детект капчи / 403 -> CHALLENGE_REQUIRED                        • FetchStreamInterceptor   │
│                                                                     • Silent AudioContext      │
└────────────────────────────────────────────────────────────────────────────────────────────────┘

2. Единая схема данных (DDL для state.db) и коды ошибок AIP-193

Схема приведена к стандарту Gate 2: STRICT-таблицы, INTEGER метки времени (*_epoch_ms), внешние ключи ON DELETE CASCADE и единый слой доступа через SqliteWriterThread + SqliteReadPool.   
Gate 5 Checklist.mdЕщё 1
SQL

PRAGMA foreign_keys = ON;

-- 1. Мастер-реестр концепций (единый ключ slug)
CREATE TABLE IF NOT EXISTS concept_documents (
    slug TEXT PRIMARY KEY,                         -- kebab-case: 'arch-sqlite-wal'
    project_id TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('draft', 'verified', 'deprecated', 'superseded')),
    current_revision INTEGER NOT NULL DEFAULT 1,
    created_at_epoch_ms INTEGER NOT NULL,
    updated_at_epoch_ms INTEGER NOT NULL
) STRICT;

-- 2. Неизменяемые ревизии концепций
CREATE TABLE IF NOT EXISTS concept_revisions (
    revision_id TEXT PRIMARY KEY,                  -- 'rev_019a...'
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

-- 3. Связи ревизий концепций с узлами H-DAG (инжекция в step_begin)
CREATE TABLE IF NOT EXISTS concept_links (
    concept_slug TEXT NOT NULL,
    plan_node_id TEXT NOT NULL,
    linked_revision_num INTEGER NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(concept_slug, plan_node_id),
    FOREIGN KEY(concept_slug) REFERENCES concept_documents(slug) ON DELETE CASCADE,
    FOREIGN KEY(plan_node_id) REFERENCES plan_nodes(node_id) ON DELETE CASCADE
) STRICT;

-- 4. Двухуровневый кэш поисков Perplexity (Exact SHA-256 + FTS5)
CREATE TABLE IF NOT EXISTS search_cache (
    request_hash TEXT PRIMARY KEY,                 -- SHA-256(norm_query|mode|focus)
    query_text TEXT NOT NULL,
    focus_mode TEXT NOT NULL,
    response_markdown TEXT NOT NULL,
    sources_json TEXT NOT NULL DEFAULT '[]',
    created_at_epoch_ms INTEGER NOT NULL,
    ttl_seconds INTEGER NOT NULL DEFAULT 86400
) STRICT;

CREATE VIRTUAL TABLE IF NOT EXISTS search_cache_fts USING fts5(
    request_hash UNINDEXED,
    query_text,
    response_markdown,
    tokenize = 'porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS trg_search_cache_ai AFTER INSERT ON search_cache BEGIN
    INSERT INTO search_cache_fts(request_hash, query_text, response_markdown)
    VALUES (new.request_hash, new.query_text, new.response_markdown);
END;

CREATE TRIGGER IF NOT EXISTS trg_search_cache_ad AFTER DELETE ON search_cache BEGIN
    DELETE FROM search_cache_fts WHERE request_hash = old.request_hash;
END;

-- 5. Персистентный реестр фоновых AsyncJob (Deep Research, BlastGate, Profile)
CREATE TABLE IF NOT EXISTS async_jobs (
    job_id TEXT PRIMARY KEY,                       -- 'job_019a...'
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

-- 6. Локальное дерево сообщений сессии и удалённые треды Obscura (Cross-Provider Delta Sync)
CREATE TABLE IF NOT EXISTS session_messages (
    msg_id TEXT PRIMARY KEY,                       -- 'msg_019a...'
    session_id TEXT NOT NULL,
    parent_msg_id TEXT,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    provider TEXT NOT NULL,                        -- 'claude', 'codex', 'opencode', 'perplexity', 'chatgpt'
    compact_summary TEXT NOT NULL,                 -- Сжатая выжимка хода для дельты
    created_at_epoch_ms INTEGER NOT NULL,
    FOREIGN KEY(parent_msg_id) REFERENCES session_messages(msg_id) ON DELETE SET NULL
) STRICT;

CREATE TABLE IF NOT EXISTS obscura_remote_threads (
    local_session_id TEXT NOT NULL,
    provider TEXT NOT NULL CHECK(provider IN ('perplexity', 'chatgpt')),
    remote_conversation_id TEXT NOT NULL,
    last_synced_local_msg_id TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0,         -- Для авто-ротации каждые 4-6 ходов
    updated_at_epoch_ms INTEGER NOT NULL,
    PRIMARY KEY(local_session_id, provider)
) STRICT;

CREATE INDEX IF NOT EXISTS idx_session_messages_parent ON session_messages(session_id, parent_msg_id);

Синхронизация кодов ошибок с Gate 0 (диапазон 5000..5999)

Вместо несогласованных VALIDATION_FAILED / PROVIDER_ERROR / DEADLINE_EXCEEDED используются канонические коды из core/errors/error_code.py:   
Gate 0 Checklist.mdЕщё 1

    SECURITY_VIOLATION (2006) — обнаружен секрет в SecretRedactor (Fail-Closed).

    RESEARCH_TIMEOUT (5004) — превышен таймаут старта или стрима от расширения.

    CONCEPT_REVISION_CONFLICT (5006) — конфликт оптимистичной блокировки expected_revision.

    OBSCURA_RATE_LIMITED (5007, WS -32001) — исчерпано окно подписки (details.retry_after_sec).

    OBSCURA_CHALLENGE_REQUIRED (5008, WS -32002) — капча Cloudflare/Arkose, передача фокуса пользователю.

    OBSCURA_AUTH_EXPIRED (5009, WS -32003) — разлогинена веб-сессия.

    OBSCURA_SELECTOR_BROKEN (5010, WS -32004) — изменилась вёрстка поля ввода; без headless-костылей, немедленный фоллбэк задачи на OpenCode Go / Codex.

3. Пять уровней человекоподобной эмуляции (Anti-Bot Bypass)

Прямые HTTP-запросы (curl_cffi) и headless-браузеры исключены из боевого пути для ChatGPT и Perplexity: все запросы исполняются исключительно внутри живой авторизованной вкладки основного браузера.

    Пайплайн ввода HumanInputSimulator: вместо прямой записи в textarea.value драйвер воспроизводит цепочку pointerover → pointermove (2–3 точки) → mousedown → focus → mouseup → click с паузами 40–140 мс, выдерживает паузу «осмысления» 350–950 мс, длинные промпты (> 80 символов) вставляет через синтетический ClipboardEvent('paste') / insertFromPaste (как человек через Ctrl+V), короткие фразы вводит порциями по 1–3 символа (35–110 мс), ждёт 450–1300 мс и кликает кнопку Send со случайным смещением ±25% от центра.

    Чтение строго из сети (FetchStreamInterceptor): в MAIN world переопределяется window.fetch; при перехвате /backend-api/conversation (ChatGPT) или /rest/sse/perplexity_ask (Perplexity) поток читается через response.clone().body.getReader(). Это полностью отвязывает парсинг от изменений CSS-классов и от виджетов Intelligent UI.

    Защита от троттлинга фоновых вкладок: расширение держит вкладки закреплёнными (pinned: true, autoDiscardable: false), на время стрима включает тихий AudioContext (gain = 0.0001), а по мере появления текста делает 1–2 плавных прокрутки scrollBy({ behavior: 'smooth' }).

    Стохастический шейпер HumanPacer:

        строгий FIFO (1 активный запрос на провайдера);

        лог-нормальный кулдаун после stream.done: 3.5–8.5 с для коротких ответов (< 1500 токенов) и 9.0–22.0 с для тяжёлых диффов (>= 1500 токенов);

        принудительная ротация треда ChatGPT каждые 4–6 ходов и жёсткий потолок контекста 40 000 токенов (при лимите Plus 54K);   
        Note Gate Perplexity (ChatGPT Instant).md

        окно тишины (Quiet Hours) для фоновых задач.

    Защита квоты Codex и ручное снятие капчи:

        в аккаунте ChatGPT отключается Higher intelligence, а драйвер проверяет, что выбран режим Instant (без списания квот Codex);

        при HTTP 403 или появлении iframe капчи расширение не борется с Turnstile, а шлёт -32002 и выводит вкладку на передний план с уведомлением в AConsole («Нужен 1 клик во вкладке»).

4. Эталонная кодовая база Python 3.15 (Single Writer + Clean Architecture)
4.1. Санитайзер секретов (secret_redactor.py)

Исправлена регулярка для некавыченных значений (API_KEY=secret...) и добавлено динамическое сканирование локального .env файла проекта.
Python

# src/aconsole/infrastructure/security/secret_redactor.py
from __future__ import annotations

import re
from pathlib import Path
from typing import Final
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


class SecretRedactor:
    """Fail-Closed инспектор утечек секретов перед отправкой во внешние веб-сервисы."""

    _PATTERNS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
        (
            "KEY_ASSIGNMENT",
            re.compile(
                r"(?i)\b(?:api_?key|access_?token|auth_?token|secret|password|passwd|private_?token)"
                r"\s*[:=]\s*['\"]?([A-Za-z0-9_\-\./+]{8,})['\"]?"
            ),
        ),
        ("BEARER_TOKEN", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9_\-\.]{16,}")),
        ("PROVIDER_KEY", re.compile(r"\b(?:sk-[A-Za-z0-9_\-]{20,}|pplx-[A-Za-z0-9]{32,}|ghp_[A-Za-z0-9]{36}|AKIA[0-9A-Z]{16})\b")),
        ("PRIVATE_KEY", re.compile(r"-----BEGIN [A-Z0-9 ]+ PRIVATE KEY-----", re.DOTALL)),
        ("SSH_KEY", re.compile(r"\bssh-(?:rsa|ed25519)\s+[A-Za-z0-9+/=]{24,}")),
        ("DB_URI_CREDS", re.compile(r"\b(?:postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis)://[^:\s/]+:[^@\s/]+@[^\s/]+")),
    )

    @classmethod
    def load_env_values(cls, workspace_root: Path | None) -> tuple[str, ...]:
        """Извлекает непустые секретные значения (длиной >= 10 символов) из локального .env."""
        if workspace_root is None:
            return ()
        env_file = workspace_root / ".env"
        if not env_file.is_file():
            return ()

        values: list[str] = []
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            _, val = line.split("=", 1)
            cleaned = val.strip().strip("'\"")
            if len(cleaned) >= 10:
                values.append(cleaned)
        return tuple(values)

    @classmethod
    def assert_clean(cls, text: str, workspace_root: Path | None = None) -> str:
        """Проверяет промпт на секреты и значения из .env. При утечке бросает SECURITY_VIOLATION."""
        for label, pattern in cls._PATTERNS:
            if pattern.search(text):
                raise AconsoleError(
                    code=ErrorCode.SECURITY_VIOLATION,
                    category=ErrorCategory.SECURITY,
                    message=f"Research prompt rejected: secret signature '{label}' detected",
                    hint="Remove credentials or replace them with placeholders before querying web providers",
                )

        for secret_val in cls.load_env_values(workspace_root):
            if secret_val in text:
                raise AconsoleError(
                    code=ErrorCode.SECURITY_VIOLATION,
                    category=ErrorCategory.SECURITY,
                    message="Research prompt rejected: literal value from project .env detected",
                    hint="Strip environment secrets from the snippet before sending to Obscura",
                )

        return text

4.2. Стохастический шейпер трафика (human_pacer.py)

Заменяет фиксированный sleep(2.0) на человекоподобные лог-нормальные интервалы, контроль потолка токенов и авто-ротацию тредов.
Python

# src/aconsole/infrastructure/research/human_pacer.py
from __future__ import annotations

import asyncio
import datetime
import math
import random
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PacerConfig:
    short_cooldown_min_s: float = 3.5
    short_cooldown_max_s: float = 8.5
    heavy_cooldown_min_s: float = 9.0
    heavy_cooldown_max_s: float = 22.0
    heavy_threshold_chars: int = 6000       # ~1500 токенов
    max_chatgpt_prompt_chars: int = 140000  # ~35K-40K токенов (потолок Plus = 54K)
    rotate_thread_min_turns: int = 4
    rotate_thread_max_turns: int = 6
    quiet_hour_start: int | None = None     # например, 2 (02:00)
    quiet_hour_end: int | None = None       # например, 7 (07:00)
    scale_factor: float = 1.0               # 0.0 для быстрых unit-тестов


class HumanPacer:
    """Формирователь человекоподобного ритма обращений к веб-подпискам."""

    def __init__(self, config: PacerConfig | None = None) -> None:
        self._cfg = config or PacerConfig()

    def compute_cooldown_seconds(self, response_chars: int) -> float:
        """Лог-нормальная задержка с учётом объёма ответа (имитация чтения человеком)."""
        if self._cfg.scale_factor <= 0.0:
            return 0.0

        is_heavy = response_chars >= self._cfg.heavy_threshold_chars
        low = self._cfg.heavy_cooldown_min_s if is_heavy else self._cfg.short_cooldown_min_s
        high = self._cfg.heavy_cooldown_max_s if is_heavy else self._cfg.short_cooldown_max_s

        # Лог-нормальное распределение: чаще ближе к нижней трети, иногда длиннее
        mu = math.log((low + high) * 0.42)
        sigma = 0.28
        raw = random.lognormvariate(mu, sigma)
        clamped = max(low, min(high, raw))
        return round(clamped * self._cfg.scale_factor, 3)

    async def sleep_after_response(self, response_chars: int) -> float:
        delay = self.compute_cooldown_seconds(response_chars)
        if delay > 0.0:
            await asyncio.sleep(delay)
        return delay

    def should_rotate_thread(self, current_turns: int) -> bool:
        """Определяет, пора ли открыть чистый чат (защита от деградации и длинных тредов)."""
        if current_turns < self._cfg.rotate_thread_min_turns:
            return False
        if current_turns >= self._cfg.rotate_thread_max_turns:
            return True
        return random.random() < 0.45

    def enforce_prompt_diet(self, provider: str, prompt: str) -> str:
        """Ограничивает размер промпта для ChatGPT Plus (потолок 54K токенов)."""
        if provider == "chatgpt" and len(prompt) > self._cfg.max_chatgpt_prompt_chars:
            keep = self._cfg.max_chatgpt_prompt_chars
            return prompt[:keep] + "\n\n[TRUNCATED_BY_OBSCURA_DIET: focus strictly on provided slice]"
        return prompt

    def is_quiet_hours(self) -> bool:
        start = self._cfg.quiet_hour_start
        end = self._cfg.quiet_hour_end
        if start is None or end is None:
            return False
        hour = datetime.datetime.now().hour
        if start <= end:
            return start <= hour < end
        return hour >= start or hour < end

4.3. Диспетчер WebSocket-моста (obscura_bridge_dispatcher.py)

Исправлена утечка _pending_rpc при таймаутах, добавлены bridge.register, tab.ensure, keep-alive bridge.ping, маппинг ошибок -32001..-32004 на AIP-193 и интеграция с HumanPacer.
Python

# src/aconsole/infrastructure/research/obscura_bridge_dispatcher.py
from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator, Protocol
from aconsole.infrastructure.research.human_pacer import HumanPacer
from aconsole.infrastructure.security.secret_redactor import SecretRedactor
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


class IWebSocketSender(Protocol):
    async def send_text(self, data: str) -> None: ...


@dataclass(slots=True)
class RemoteWorkerInfo:
    provider: str
    tab_id: int
    status: str  # 'ready' | 'busy' | 'challenge' | 'unauthenticated'
    active_conversation_id: str | None = None


class ObscuraBridgeDispatcher:
    """WebSocket JSON-RPC 2.0 диспетчер к расширению Obscura с FIFO-очередями и HumanPacer."""

    _WS_ERROR_MAP: dict[int, ErrorCode] = {
        -32001: ErrorCode.OBSCURA_RATE_LIMITED,
        -32002: ErrorCode.OBSCURA_CHALLENGE_REQUIRED,
        -32003: ErrorCode.OBSCURA_AUTH_EXPIRED,
        -32004: ErrorCode.OBSCURA_SELECTOR_BROKEN,
    }

    def __init__(
        self,
        pacer: HumanPacer | None = None,
        workspace_root: Path | None = None,
    ) -> None:
        self._pacer = pacer or HumanPacer()
        self._workspace_root = workspace_root
        self._active_ws: IWebSocketSender | None = None
        self._workers: dict[str, RemoteWorkerInfo] = {}
        self._active_streams: dict[str, asyncio.Queue[dict[str, Any] | None]] = {}
        self._pending_rpc: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self._provider_locks: dict[str, asyncio.Lock] = {
            "perplexity": asyncio.Lock(),
            "chatgpt": asyncio.Lock(),
        }
        self._ping_task: asyncio.Task[None] | None = None

    def register_client_connection(self, ws: IWebSocketSender) -> None:
        self._active_ws = ws
        if self._ping_task is None or self._ping_task.done():
            self._ping_task = asyncio.create_task(self._keepalive_loop())

    def unregister_client_connection(self) -> None:
        self._active_ws = None
        self._workers.clear()
        if self._ping_task and not self._ping_task.done():
            self._ping_task.cancel()
        for fut in self._pending_rpc.values():
            if not fut.done():
                fut.set_exception(
                    AconsoleError(
                        code=ErrorCode.INFRA_UNAVAILABLE,
                        category=ErrorCategory.INFRA,
                        message="Obscura browser extension disconnected",
                    )
                )
        self._pending_rpc.clear()

    async def _keepalive_loop(self) -> None:
        """Каждые 20 с сбрасывает таймер усыпления Manifest V3 Service Worker."""
        try:
            while self._active_ws is not None:
                await asyncio.sleep(20.0)
                if self._active_ws is not None:
                    await self._active_ws.send_text(
                        json.dumps({"jsonrpc": "2.0", "method": "bridge.ping", "params": {}})
                    )
        except asyncio.CancelledError:
            pass

    async def handle_incoming_message(self, raw_json: str) -> None:
        msg: dict[str, Any] = json.loads(raw_json)

        # 1. Ответ на исходящий RPC-запрос
        if "id" in msg and ("result" in msg or "error" in msg):
            req_id = str(msg["id"])
            future = self._pending_rpc.pop(req_id, None)
            if future and not future.done():
                if "error" in msg:
                    future.set_exception(self._map_rpc_error(msg["error"]))
                else:
                    future.set_result(msg.get("result", {}))
            return

        method = str(msg.get("method", ""))
        params: dict[str, Any] = msg.get("params", {})

        # 2. Регистрация вкладок от расширения
        if method == "bridge.register":
            for w in params.get("workers", []):
                info = RemoteWorkerInfo(
                    provider=str(w["provider"]),
                    tab_id=int(w["tab_id"]),
                    status=str(w.get("status", "ready")),
                    active_conversation_id=w.get("active_conversation_id"),
                )
                self._workers[info.provider] = info
            return

        # 3. Потоковые уведомления (stream.chunk / stream.done / stream.error)
        stream_id = params.get("stream_id")
        if isinstance(stream_id, str) and stream_id in self._active_streams:
            queue = self._active_streams[stream_id]
            if method == "stream.chunk":
                await queue.put(params)
            elif method == "stream.done":
                await queue.put({"_done": True, **params})
                await queue.put(None)
            elif method == "stream.error":
                await queue.put({"_error": params})
                await queue.put(None)

    async def _send_rpc(self, method: str, params: dict[str, Any], timeout_s: float = 15.0) -> dict[str, Any]:
        if self._active_ws is None:
            raise AconsoleError(
                code=ErrorCode.INFRA_UNAVAILABLE,
                category=ErrorCategory.INFRA,
                message="Obscura browser extension is not connected",
                hint="Open your browser with the Obscura MV3 extension enabled",
            )

        req_id = f"req_{uuid.uuid4().hex[:10]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending_rpc[req_id] = future

        try:
            await self._active_ws.send_text(
                json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
            )
            return await asyncio.wait_for(future, timeout=timeout_s)
        except asyncio.TimeoutError as err:
            raise AconsoleError(
                code=ErrorCode.RESEARCH_TIMEOUT,
                category=ErrorCategory.INFRA,
                message=f"Obscura RPC '{method}' timed out after {timeout_s}s",
                retryable=True,
            ) from err
        finally:
            # Гарантированное удаление req_id исключает утечку памяти при таймаутах
            self._pending_rpc.pop(req_id, None)

    async def ensure_tab(self, provider: str, conversation_id: str | None = None) -> int:
        """Гарантирует наличие закреплённой вкладки провайдера с autoDiscardable=false."""
        res = await self._send_rpc(
            "tab.ensure",
            {
                "provider": provider,
                "conversation_id": conversation_id,
                "pinned": True,
                "prevent_discard": True,
            },
            timeout_s=15.0,
        )
        tab_id = int(res["tab_id"])
        self._workers[provider] = RemoteWorkerInfo(
            provider=provider,
            tab_id=tab_id,
            status=str(res.get("status", "ready")),
            active_conversation_id=conversation_id,
        )
        return tab_id

    async def execute_query(
        self,
        provider: str,
        model: str,
        prompt: str,
        conversation_id: str | None = None,
        options: dict[str, Any] | None = None,
        background_task: bool = False,
    ) -> AsyncIterator[dict[str, Any]]:
        """Выполняет потоковый запрос через живую вкладку с FIFO-локом и HumanPacer."""
        if background_task and self._pacer.is_quiet_hours():
            raise AconsoleError(
                code=ErrorCode.OBSCURA_RATE_LIMITED,
                category=ErrorCategory.INFRA,
                message="Background Obscura task deferred during configured quiet hours",
                retryable=True,
            )

        clean_prompt = SecretRedactor.assert_clean(prompt, workspace_root=self._workspace_root)
        diet_prompt = self._pacer.enforce_prompt_diet(provider, clean_prompt)

        lock = self._provider_locks.setdefault(provider, asyncio.Lock())
        async with lock:
            worker = self._workers.get(provider)
            tab_id = worker.tab_id if worker else await self.ensure_tab(provider, conversation_id)

            stream_id = f"strm_{uuid.uuid4().hex[:10]}"
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
            self._active_streams[stream_id] = queue
            response_chars = 0

            try:
                await self._send_rpc(
                    "prompt.execute",
                    {
                        "stream_id": stream_id,
                        "tab_id": tab_id,
                        "provider": provider,
                        "model": model,
                        "conversation_id": conversation_id,
                        "prompt": diet_prompt,
                        "provider_options": options or {},
                    },
                    timeout_s=20.0,
                )

                while True:
                    packet = await asyncio.wait_for(queue.get(), timeout=180.0)
                    if packet is None:
                        break
                    if "_error" in packet:
                        raise self._map_rpc_error(packet["_error"])
                    delta = packet.get("delta")
                    if isinstance(delta, str):
                        response_chars += len(delta)
                    yield packet
            except asyncio.TimeoutError as err:
                raise AconsoleError(
                    code=ErrorCode.RESEARCH_TIMEOUT,
                    category=ErrorCategory.INFRA,
                    message=f"Stream timeout waiting for chunks from '{provider}'",
                    retryable=True,
                ) from err
            finally:
                self._active_streams.pop(stream_id, None)
                await self._pacer.sleep_after_response(response_chars)

    def _map_rpc_error(self, err_obj: dict[str, Any]) -> AconsoleError:
        raw_code = int(err_obj.get("code", -32603))
        mapped = self._WS_ERROR_MAP.get(raw_code, ErrorCode.INFRA_UNAVAILABLE)
        msg = str(err_obj.get("message", "Obscura bridge error"))
        data = err_obj.get("data") or {}
        hint = None
        if mapped == ErrorCode.OBSCURA_CHALLENGE_REQUIRED:
            hint = "Switch to the browser tab and complete the single Cloudflare/Arkose check"
        elif mapped == ErrorCode.OBSCURA_SELECTOR_BROKEN:
            hint = "Fallback task to OpenCode Go (DeepSeek-V4.1-Flash) or Codex and update selector config"
        return AconsoleError(
            code=mapped,
            category=ErrorCategory.INFRA,
            message=msg,
            retryable=(mapped == ErrorCode.OBSCURA_RATE_LIMITED),
            hint=hint,
            details=data if isinstance(data, dict) else {},
        )

4.4. Межпровайдерная дельта-синхронизация (cross_provider_delta_sync.py)

Реализует рекурсивный CTE поверх SqliteReadPool и SqliteWriterThread, вычисляя пропущенные ходы других агентов и управляя авто-ротацией веб-тредов.
Python

# src/aconsole/application/services/cross_provider_delta_sync.py
from __future__ import annotations

import time
from dataclasses import dataclass
from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, SqlWriteOperation
from aconsole.infrastructure.research.human_pacer import HumanPacer


@dataclass(frozen=True, slots=True)
class SyncedPromptEnvelope:
    effective_prompt: str
    remote_conversation_id: str | None
    rotated_new_thread: bool
    delta_messages_injected: int


class CrossProviderDeltaSync:
    """Склейка контекста между Claude/Codex/OpenCode и веб-тредами Obscura через Recursive CTE."""

    def __init__(
        self,
        reader: SqliteReadPool,
        writer: SqliteWriterThread,
        pacer: HumanPacer,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._pacer = pacer

    async def prepare_prompt(
        self,
        local_session_id: str,
        provider: str,
        active_head_msg_id: str | None,
        user_prompt: str,
    ) -> SyncedPromptEnvelope:
        row = await self._reader.fetch_one(
            """
            SELECT remote_conversation_id, last_synced_local_msg_id, turn_count
            FROM obscura_remote_threads
            WHERE local_session_id = :sid AND provider = :prov;
            """,
            {"sid": local_session_id, "prov": provider},
        )

        # Проверка необходимости ротации треда (4-6 ходов)
        if row is None or self._pacer.should_rotate_thread(int(row["turn_count"])):
            return SyncedPromptEnvelope(
                effective_prompt=user_prompt,
                remote_conversation_id=None,
                rotated_new_thread=(row is not None),
                delta_messages_injected=0,
            )

        remote_conv_id = str(row["remote_conversation_id"])
        last_synced = row["last_synced_local_msg_id"]

        # Fast Path: сторонних ходов не было
        if active_head_msg_id is None or active_head_msg_id == last_synced:
            return SyncedPromptEnvelope(
                effective_prompt=user_prompt,
                remote_conversation_id=remote_conv_id,
                rotated_new_thread=False,
                delta_messages_injected=0,
            )

        # Delta Bridge Path: рекурсивный обход предков от active_head до last_synced
        delta_rows = await self._reader.fetch_all(
            """
            WITH RECURSIVE ancestor_chain(msg_id, parent_msg_id, role, provider, compact_summary, depth) AS (
                SELECT msg_id, parent_msg_id, role, provider, compact_summary, 0
                FROM session_messages
                WHERE msg_id = :head_id AND session_id = :sid
                UNION ALL
                SELECT m.msg_id, m.parent_msg_id, m.role, m.provider, m.compact_summary, ac.depth + 1
                FROM session_messages m
                JOIN ancestor_chain ac ON m.msg_id = ac.parent_msg_id
                WHERE ac.msg_id != COALESCE(:last_synced, '')
                  AND ac.depth < 12
            )
            SELECT role, provider, compact_summary
            FROM ancestor_chain
            WHERE msg_id != COALESCE(:last_synced, '')
            ORDER BY depth DESC;
            """,
            {"head_id": active_head_msg_id, "sid": local_session_id, "last_synced": last_synced},
        )

        if not delta_rows:
            return SyncedPromptEnvelope(
                effective_prompt=user_prompt,
                remote_conversation_id=remote_conv_id,
                rotated_new_thread=False,
                delta_messages_injected=0,
            )

        lines = ["[Context Sync: Intermediate steps executed by other agents]"]
        for d in delta_rows:
            lines.append(f"{str(d['role']).upper()} ({d['provider']}): {d['compact_summary']}")
        lines.append("[End of Context Sync]\n")
        lines.append(user_prompt)

        return SyncedPromptEnvelope(
            effective_prompt="\n".join(lines),
            remote_conversation_id=remote_conv_id,
            rotated_new_thread=False,
            delta_messages_injected=len(delta_rows),
        )

    async def commit_sync_state(
        self,
        local_session_id: str,
        provider: str,
        remote_conversation_id: str,
        new_head_msg_id: str | None,
        reset_turns: bool = False,
    ) -> None:
        now_ms = int(time.time() * 1000)
        op = SqlWriteOperation(
            query="""
                INSERT INTO obscura_remote_threads (
                    local_session_id, provider, remote_conversation_id,
                    last_synced_local_msg_id, turn_count, updated_at_epoch_ms
                ) VALUES (
                    :sid, :prov, :rcid, :head, 1, :now
                )
                ON CONFLICT(local_session_id, provider) DO UPDATE SET
                    remote_conversation_id = excluded.remote_conversation_id,
                    last_synced_local_msg_id = excluded.last_synced_local_msg_id,
                    turn_count = CASE WHEN :reset = 1 THEN 1 ELSE turn_count + 1 END,
                    updated_at_epoch_ms = excluded.updated_at_epoch_ms;
            """,
            params={
                "sid": local_session_id,
                "prov": provider,
                "rcid": remote_conversation_id,
                "head": new_head_msg_id,
                "now": now_ms,
                "reset": 1 if reset_turns else 0,
            },
        )
        await self._writer.execute_write([op])

4.5. Менеджер концепций, кэша и AsyncJob (concept_research_manager.py)

Переведён на SqliteReadPool + SqliteWriterThread, исправлен баг с извлечением row["current_revision"], возвращён двухуровневый кэш search_cache + FTS5, добавлена оптимистичная блокировка expected_revision и дефолтный фокус internet для deep_research (с опциональным scholar).
Python

# src/aconsole/application/services/concept_research_manager.py
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, Sequence
from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, SqlWriteOperation
from aconsole.infrastructure.research.obscura_bridge_dispatcher import ObscuraBridgeDispatcher
from aconsole.core.tools.id_generator import IdGenerator
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class ConceptSearchOutput:
    markdown: str
    citations: tuple[dict[str, str], ...]
    from_cache: bool
    revision_num: int | None = None


class ConceptResearchManager:
    """Координатор контура Perplexity Pro: 2-уровневый кэш, ревизии slug и AsyncJob."""

    def __init__(
        self,
        reader: SqliteReadPool,
        writer: SqliteWriterThread,
        dispatcher: ObscuraBridgeDispatcher,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._dispatcher = dispatcher

    @staticmethod
    def _compute_cache_hash(query: str, mode: str, focus: str) -> str:
        norm = " ".join(query.strip().lower().split())
        return hashlib.sha256(f"{norm}|{mode}|{focus}".encode("utf-8")).hexdigest()

    async def search_concept(
        self,
        prompt: str,
        focus: str = "internet",
        use_cache: bool = True,
    ) -> ConceptSearchOutput:
        """Быстрый поиск Perplexity Pro (mode='concept') с проверкой SHA-256 кэша."""
        req_hash = self._compute_cache_hash(prompt, "perplexity_concept", focus)
        now_ms = int(time.time() * 1000)

        if use_cache:
            cached = await self._reader.fetch_one(
                """
                SELECT response_markdown, sources_json
                FROM search_cache
                WHERE request_hash = :h AND (:now - created_at_epoch_ms) < (ttl_seconds * 1000);
                """,
                {"h": req_hash, "now": now_ms},
            )
            if cached is not None:
                return ConceptSearchOutput(
                    markdown=str(cached["response_markdown"]),
                    citations=tuple(json.loads(str(cached["sources_json"]))),
                    from_cache=True,
                )

        chunks: list[str] = []
        citations: list[dict[str, str]] = []
        options = {
            "perplexity_focus": focus,
            "perplexity_mode": "copilot",
            "sources": ["web"] if focus == "internet" else ([] if focus == "writing" else ["web", "scholar"]),
        }

        async for pkt in self._dispatcher.execute_query("perplexity", "sonar-pro", prompt, options=options):
            if "delta" in pkt and isinstance(pkt["delta"], str):
                chunks.append(pkt["delta"])
            if "citations" in pkt and isinstance(pkt["citations"], list):
                citations.extend(pkt["citations"])

        body_md = "".join(chunks)
        await self._writer.execute_write([
            SqlWriteOperation(
                query="""
                    INSERT OR REPLACE INTO search_cache (
                        request_hash, query_text, focus_mode, response_markdown,
                        sources_json, created_at_epoch_ms, ttl_seconds
                    ) VALUES (:h, :q, :f, :md, :src, :now, 86400);
                """,
                params={
                    "h": req_hash,
                    "q": prompt,
                    "f": focus,
                    "md": body_md,
                    "src": json.dumps(citations),
                    "now": int(time.time() * 1000),
                },
            )
        ])
        return ConceptSearchOutput(markdown=body_md, citations=tuple(citations), from_cache=False)

    async def save_concept_revision(
        self,
        project_id: str,
        slug: str,
        title: str,
        markdown_content: str,
        sources: Sequence[dict[str, str]],
        mode: str = "perplexity_concept",
        expected_revision: int | None = None,
        author_role: str = "agent",
    ) -> int:
        """Атомарное сохранение ревизии концепции с оптимистичной блокировкой expected_revision."""
        now_ms = int(time.time() * 1000)
        row = await self._reader.fetch_one(
            "SELECT current_revision FROM concept_documents WHERE slug = :slug;",
            {"slug": slug},
        )
        current_rev = int(row["current_revision"]) if row is not None else 0

        if expected_revision is not None and current_rev != expected_revision:
            raise AconsoleError(
                code=ErrorCode.CONCEPT_REVISION_CONFLICT,
                category=ErrorCategory.DOMAIN,
                message=f"Concept '{slug}' revision mismatch: expected {expected_revision}, actual {current_rev}",
                hint="Read latest revision with concept_get before saving an update",
            )

        next_rev = current_rev + 1
        rev_id = IdGenerator.generate("rev")

        ops = [
            SqlWriteOperation(
                query="""
                    INSERT INTO concept_documents (
                        slug, project_id, title, status, current_revision,
                        created_at_epoch_ms, updated_at_epoch_ms
                    ) VALUES (:slug, :prj, :title, 'verified', :rev, :now, :now)
                    ON CONFLICT(slug) DO UPDATE SET
                        title = excluded.title,
                        current_revision = :rev,
                        updated_at_epoch_ms = :now;
                """,
                params={"slug": slug, "prj": project_id, "title": title, "rev": next_rev, "now": now_ms},
            ),
            SqlWriteOperation(
                query="""
                    INSERT INTO concept_revisions (
                        revision_id, concept_slug, revision_num, research_mode, summary,
                        markdown_content, sources_json, author_role, created_at_epoch_ms
                    ) VALUES (:rid, :slug, :rev, :mode, :sum, :md, :src, :role, :now);
                """,
                params={
                    "rid": rev_id,
                    "slug": slug,
                    "rev": next_rev,
                    "mode": mode,
                    "sum": title,
                    "md": markdown_content,
                    "src": json.dumps(list(sources)),
                    "role": author_role,
                    "now": now_ms,
                },
            ),
        ]
        await self._writer.execute_write(ops)
        return next_rev

    async def start_deep_research_job(
        self,
        project_id: str,
        slug: str,
        title: str,
        prompt: str,
        focus: str = "internet",  # Дефолт 'internet' сохраняет docs, GitHub и RFC
    ) -> str:
        """Создаёт запись AsyncJob в state.db и запускает фоновое исследование Perplexity."""
        job_id = IdGenerator.generate("job")
        now_ms = int(time.time() * 1000)

        await self._writer.execute_write([
            SqlWriteOperation(
                query="""
                    INSERT INTO async_jobs (
                        job_id, kind, ref_id, status, progress_pct, stage_label,
                        created_at_epoch_ms, updated_at_epoch_ms
                    ) VALUES (:jid, 'perplexity_deep', :slug, 'running', 5, 'Подготовка исследования...', :now, :now);
                """,
                params={"jid": job_id, "slug": slug, "now": now_ms},
            )
        ])

        asyncio.create_task(self._run_deep_worker(job_id, project_id, slug, title, prompt, focus))
        return job_id

    async def _run_deep_worker(
        self,
        job_id: str,
        project_id: str,
        slug: str,
        title: str,
        prompt: str,
        focus: str,
    ) -> None:
        try:
            await self._update_job(job_id, "running", 25, "Сбор документации и первоисточников...")
            chunks: list[str] = []
            citations: list[dict[str, str]] = []
            options = {"perplexity_focus": focus, "perplexity_mode": "copilot", "deep_research": True}

            async for pkt in self._dispatcher.execute_query(
                "perplexity", "sonar-pro", prompt, options=options, background_task=True
            ):
                if "delta" in pkt and isinstance(pkt["delta"], str):
                    chunks.append(pkt["delta"])
                if "citations" in pkt and isinstance(pkt["citations"], list):
                    citations.extend(pkt["citations"])

            await self._update_job(job_id, "running", 85, "Фиксация ревизии в реестре концепций...")
            rev_num = await self.save_concept_revision(
                project_id=project_id,
                slug=slug,
                title=title,
                markdown_content="".join(chunks),
                sources=citations,
                mode="perplexity_deep",
            )
            await self._update_job(
                job_id,
                "succeeded",
                100,
                "Завершено",
                result_json=json.dumps({"slug": slug, "revision": rev_num, "sources_count": len(citations)}),
            )
        except Exception as err:
            await self._update_job(
                job_id,
                "failed",
                100,
                "Ошибка исследования",
                error_json=json.dumps({"error": str(err)}),
            )

    async def _update_job(
        self,
        job_id: str,
        status: str,
        pct: int,
        label: str,
        result_json: str | None = None,
        error_json: str | None = None,
    ) -> None:
        await self._writer.execute_write([
            SqlWriteOperation(
                query="""
                    UPDATE async_jobs
                    SET status = :st, progress_pct = :pct, stage_label = :lbl,
                        result_json = COALESCE(:res, result_json),
                        error_json = COALESCE(:err, error_json),
                        updated_at_epoch_ms = :now
                    WHERE job_id = :jid;
                """,
                params={
                    "st": status,
                    "pct": pct,
                    "lbl": label,
                    "res": result_json,
                    "err": error_json,
                    "now": int(time.time() * 1000),
                    "jid": job_id,
                },
            )
        ])

    async def get_job_status(self, job_id: str) -> dict[str, Any]:
        row = await self._reader.fetch_one("SELECT * FROM async_jobs WHERE job_id = :jid;", {"jid": job_id})
        if row is None:
            raise AconsoleError(
                code=ErrorCode.NOT_FOUND,
                category=ErrorCategory.VALIDATION,
                message=f"Async job '{job_id}' not found",
            )
        return dict(row)

4.6. Резервный воркер ChatGPT Instant, review_diff и Circuit Breaker (instant_worker_service.py)

Обеспечивает бесплатное «второе мнение» для ревью диффов и защищённый фоллбэк на OpenCode Go (DeepSeek-V4.1-Flash) или Codex после 2 сбоев.
Python

# src/aconsole/application/services/instant_worker_service.py
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable
from aconsole.infrastructure.research.obscura_bridge_dispatcher import ObscuraBridgeDispatcher
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class SecondOpinionVerdict:
    approved: bool
    issues: tuple[str, ...]
    raw_text: str


@dataclass(frozen=True, slots=True)
class WorkerDispatchResult:
    handled_by: str         # 'chatgpt_instant' | 'escalated_opencode_go'
    extracted_patch: str | None
    escalation_reason: str | None = None


class InstantWorkerService:
    """Воркер ChatGPT Web Instant (Second Opinion + аварийный Tier-0 с Circuit Breaker)."""

    _SUPPRESS_UI_HEADER = (
        "SYSTEM RULES: Reply strictly in plain Markdown. Do NOT render interactive widgets, "
        "charts, canvas cards, or Intelligent UI components. Be concise and exact.\n\n"
    )
    _PATCH_RE = re.compile(r"<patch>(.*?)</patch>", re.DOTALL)

    def __init__(self, dispatcher: ObscuraBridgeDispatcher, max_instant_failures: int = 2) -> None:
        self._dispatcher = dispatcher
        self._max_failures = max_instant_failures

    async def review_diff_second_opinion(self, l1_contract: str, unified_diff: str) -> SecondOpinionVerdict:
        """Бесплатное независимое ревью диффа перед запуском тяжёлого gate_blast."""
        prompt = (
            f"{self._SUPPRESS_UI_HEADER}"
            "Perform a strict code review of the unified diff against the contract. "
            "List ONLY real bugs, security flaws, type mismatches, or contract violations as bullet points. "
            "If everything is clean, output exactly: VERDICT: OK\n\n"
            f"### CONTRACT\n{l1_contract}\n\n### DIFF\n```diff\n{unified_diff}\n```"
        )
        options = {"chatgpt_reasoning_effort": "instant", "suppress_intelligent_ui": True}
        chunks: list[str] = []

        async for pkt in self._dispatcher.execute_query("chatgpt", "gpt-6-sol", prompt, options=options):
            if "delta" in pkt and isinstance(pkt["delta"], str):
                chunks.append(pkt["delta"])

        text = "".join(chunks).strip()
        if "VERDICT: OK" in text:
            return SecondOpinionVerdict(approved=True, issues=(), raw_text=text)

        issues = tuple(
            line.lstrip("-*• ").strip()
            for line in text.splitlines()
            if line.strip().startswith(("-", "*", "•"))
        )
        return SecondOpinionVerdict(approved=False, issues=issues or (text[:400],), raw_text=text)

    async def execute_fallback_with_circuit_breaker(
        self,
        task_prompt: str,
        local_validator: Callable[[str], tuple[bool, str]],
    ) -> WorkerDispatchResult:
        """Пытается решить листовую задачу в ChatGPT Instant; после 2 сбоев эскалирует в OpenCode Go."""
        last_error = ""
        for attempt in range(1, self._max_failures + 1):
            wrapped = (
                f"{self._SUPPRESS_UI_HEADER}"
                "Return ONLY the resulting code wrapped inside <patch>...</patch> tags.\n"
                f"{f'Previous validation error to fix: {last_error}' if last_error else ''}\n\n"
                f"{task_prompt}"
            )
            options = {"chatgpt_reasoning_effort": "instant", "suppress_intelligent_ui": True}
            try:
                chunks: list[str] = []
                async for pkt in self._dispatcher.execute_query("chatgpt", "gpt-6-sol", wrapped, options=options):
                    if "delta" in pkt and isinstance(pkt["delta"], str):
                        chunks.append(pkt["delta"])

                raw = "".join(chunks)
                match = self._PATCH_RE.search(raw)
                if not match:
                    last_error = "Missing <patch>...</patch> envelope in output"
                    continue

                patch_code = match.group(1).strip()
                valid, err_msg = local_validator(patch_code)
                if valid:
                    return WorkerDispatchResult(handled_by="chatgpt_instant", extracted_patch=patch_code)
                last_error = err_msg
            except AconsoleError as err:
                if err.code in (
                    ErrorCode.OBSCURA_CHALLENGE_REQUIRED,
                    ErrorCode.OBSCURA_RATE_LIMITED,
                    ErrorCode.OBSCURA_SELECTOR_BROKEN,
                ):
                    return WorkerDispatchResult(
                        handled_by="escalated_opencode_go",
                        extracted_patch=None,
                        escalation_reason=f"Instant circuit opened immediately: {err.code.value}",
                    )
                last_error = err.message

        return WorkerDispatchResult(
            handled_by="escalated_opencode_go",
            extracted_patch=None,
            escalation_reason=f"Circuit Breaker tripped after {self._max_failures} failures: {last_error}",
        )

5. Эталонная реализация браузерного расширения Obscura (Manifest V3)
5.1. Манифест расширения (manifest.json)
JSON

{
  "manifest_version": 3,
  "name": "Obscura Bridge for AConsole",
  "version": "2.0.0",
  "permissions": ["tabs", "scripting", "storage"],
  "host_permissions": [
    "https://chatgpt.com/*",
    "https://www.perplexity.ai/*"
  ],
  "background": {
    "service_worker": "background.js",
    "type": "module"
  },
  "content_scripts": [
    {
      "matches": ["https://chatgpt.com/*", "https://www.perplexity.ai/*"],
      "js": ["content_bridge.js"],
      "run_at": "document_start"
    },
    {
      "matches": ["https://chatgpt.com/*", "https://www.perplexity.ai/*"],
      "js": ["page_driver.js"],
      "world": "MAIN",
      "run_at": "document_start"
    }
  ]
}

5.2. Фоновый Service Worker (background.js)
JavaScript

// obscura-ext/background.js
const WS_URL = "ws://127.0.0.1:8765/ws/bridge";
let ws = null;

async function getToken() {
  const data = await chrome.storage.local.get(["obscura_token"]);
  return data.obscura_token || "dev_local_token";
}

async function connect() {
  const token = await getToken();
  ws = new WebSocket(`${WS_URL}?token=${encodeURIComponent(token)}`);

  ws.onopen = async () => {
    await broadcastRegisteredTabs();
  };

  ws.onmessage = async (event) => {
    const msg = JSON.parse(event.data);
    if (msg.method === "bridge.ping") return; // Keep-alive SW

    if (msg.method === "tab.ensure") {
      try {
        const res = await handleTabEnsure(msg.params);
        ws.send(JSON.stringify({ jsonrpc: "2.0", id: msg.id, result: res }));
      } catch (err) {
        ws.send(JSON.stringify({ jsonrpc: "2.0", id: msg.id, error: { code: -32603, message: String(err) } }));
      }
      return;
    }

    if (msg.method === "prompt.execute" || msg.method === "prompt.abort") {
      chrome.tabs.sendMessage(msg.params.tab_id, msg, (resp) => {
        if (chrome.runtime.lastError) {
          ws.send(JSON.stringify({
            jsonrpc: "2.0",
            id: msg.id,
            error: { code: -32004, message: chrome.runtime.lastError.message }
          }));
          return;
        }
        ws.send(JSON.stringify({ jsonrpc: "2.0", id: msg.id, ...resp }));
      });
    }
  };

  ws.onclose = () => {
    ws = null;
    setTimeout(connect, 3000);
  };
}

async function handleTabEnsure({ provider, conversation_id, pinned, prevent_discard }) {
  const baseUrl = provider === "perplexity" ? "https://www.perplexity.ai/" : "https://chatgpt.com/";
  const targetUrl = (provider === "chatgpt" && conversation_id) ? `${baseUrl}c/${conversation_id}` : baseUrl;

  const existing = await chrome.tabs.query({ url: `${baseUrl}*` });
  let tab = existing[0];
  if (!tab) {
    tab = await chrome.tabs.create({ url: targetUrl, active: false, pinned: Boolean(pinned) });
  } else if (conversation_id === null && provider === "chatgpt" && tab.url.includes("/c/")) {
    // Ротация треда: открываем чистый чат
    tab = await chrome.tabs.update(tab.id, { url: baseUrl });
  }

  if (prevent_discard) {
    await chrome.tabs.update(tab.id, { autoDiscardable: false, pinned: Boolean(pinned) });
  }
  return { tab_id: tab.id, status: "ready", url: tab.url || targetUrl };
}

async function broadcastRegisteredTabs() {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  const tabs = await chrome.tabs.query({ url: ["https://chatgpt.com/*", "https://www.perplexity.ai/*"] });
  const workers = tabs.map((t) => ({
    provider: t.url.includes("perplexity.ai") ? "perplexity" : "chatgpt",
    tab_id: t.id,
    window_id: t.windowId,
    url: t.url,
    status: "ready",
  }));
  ws.send(JSON.stringify({ jsonrpc: "2.0", method: "bridge.register", params: { workers } }));
}

// Проброс потоковых чанков из content_bridge -> Python Sidecar
chrome.runtime.onMessage.addListener((msg) => {
  if (!ws || ws.readyState !== WebSocket.OPEN) return;
  if (msg.method === "stream.chunk" || msg.method === "stream.done" || msg.method === "stream.error") {
    ws.send(JSON.stringify(msg));
    // При появлении капчи — вывести вкладку на передний план для 1 клика человеком
    if (msg.method === "stream.error" && msg.params?.code === -32002 && msg.params?.tab_id) {
      chrome.tabs.update(msg.params.tab_id, { active: true });
    }
  }
});

connect();

5.3. Драйвер эмуляции человека и перехватчик fetch (page_driver.js, MAIN world)
JavaScript

// obscura-ext/page_driver.js (выполняется в world: "MAIN")
(() => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const rand = (min, max) => min + Math.random() * (max - min);

  let activeStreamId = null;
  let silentAudioCtx = null;

  function startAntiThrottleAudio() {
    try {
      if (silentAudioCtx) return;
      const Ctx = window.AudioContext || window.webkitAudioContext;
      silentAudioCtx = new Ctx();
      const osc = silentAudioCtx.createOscillator();
      const gain = silentAudioCtx.createGain();
      gain.gain.value = 0.0001; // Неслышимый поток защищает вкладку от заморозки Chromium
      osc.connect(gain);
      gain.connect(silentAudioCtx.destination);
      osc.start();
    } catch (_) {}
  }

  function stopAntiThrottleAudio() {
    if (silentAudioCtx) {
      silentAudioCtx.close().catch(() => {});
      silentAudioCtx = null;
    }
  }

  // 1. ПЕРЕХВАТ СЕТЕВОГО SSE ПОТОКА (без хрупкого парсинга DOM-верстки)
  const originalFetch = window.fetch;
  window.fetch = async function (...args) {
    const response = await originalFetch.apply(this, args);
    const url = typeof args[0] === "string" ? args[0] : (args[0]?.url || "");
    const isTarget =
      url.includes("/backend-api/f/conversation") ||
      url.includes("/backend-api/conversation") ||
      url.includes("/rest/sse/perplexity_ask");

    if (!isTarget || !activeStreamId) return response;

    if (response.status === 403) {
      emitToBridge("stream.error", { stream_id: activeStreamId, code: -32002, message: "Cloudflare/Arkose challenge (403)" });
      return response;
    }
    if (response.status === 429) {
      emitToBridge("stream.error", { stream_id: activeStreamId, code: -32001, message: "Provider rate limit (429)" });
      return response;
    }

    const cloned = response.clone();
    const streamId = activeStreamId;
    pumpReadableStream(cloned, streamId, url.includes("perplexity")).finally(() => {
      if (activeStreamId === streamId) activeStreamId = null;
      stopAntiThrottleAudio();
    });
    return response;
  };

  async function pumpReadableStream(response, streamId, isPerplexity) {
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let seq = 0;

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";

      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (payload === "[DONE]") continue;

        try {
          const parsed = JSON.parse(payload);
          const { delta, citations } = extractNormalizedDelta(parsed, isPerplexity);
          if (delta || (citations && citations.length)) {
            emitToBridge("stream.chunk", { stream_id: streamId, seq: ++seq, delta, citations });
            if (seq % 18 === 0) {
              // Периодическая человеческая прокрутка при чтении длинного ответа
              window.scrollBy({ top: rand(120, 260), behavior: "smooth" });
            }
          }
        } catch (_) {}
      }
    }
    emitToBridge("stream.done", { stream_id: streamId, finish_reason: "stop" });
  }

  function extractNormalizedDelta(parsed, isPerplexity) {
    if (isPerplexity && parsed.text) {
      const inner = JSON.parse(parsed.text);
      const citations = (inner.web_results || []).map((w) => ({ title: w.name || "", url: w.url || "" }));
      return { delta: inner.answer_delta || inner.answer || "", citations };
    }
    const parts = parsed?.message?.content?.parts;
    return { delta: Array.isArray(parts) ? String(parts[0] || "") : "", citations: [] };
  }

  // 2. ИМИТАЦИЯ ВВОДА ЧЕЛОВЕКА (Pointer -> Focus -> Paste/Typing -> Randomized Click)
  async function humanClick(el) {
    const rect = el.getBoundingClientRect();
    const cx = rect.left + rect.width * rand(0.25, 0.75);
    const cy = rect.top + rect.height * rand(0.25, 0.75);

    for (const type of ["pointerover", "pointermove", "mousedown", "mouseup", "click"]) {
      el.dispatchEvent(new MouseEvent(type, { bubbles: true, cancelable: true, clientX: cx, clientY: cy }));
      await sleep(rand(28, 95));
    }
  }

  async function humanInputAndSubmit(prompt, provider) {
    const inputEl =
      document.querySelector("#prompt-textarea") ||
      document.querySelector("textarea[placeholder]") ||
      document.querySelector("[contenteditable='true']");
    if (!inputEl) {
      throw { code: -32004, message: `Prompt input selector not found for ${provider}` };
    }

    await humanClick(inputEl);
    inputEl.focus();
    await sleep(rand(350, 920)); // Пауза осмысления

    if (prompt.length > 80) {
      // Имитация Ctrl+V для больших промптов с кодом
      const dt = new DataTransfer();
      dt.setData("text/plain", prompt);
      const pasteEvent = new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true });
      const handled = !inputEl.dispatchEvent(pasteEvent);
      if (!handled) {
        document.execCommand("insertText", false, prompt);
      }
      inputEl.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertFromPaste", data: prompt }));
    } else {
      // Неравномерная печать для коротких фраз
      for (let i = 0; i < prompt.length; i += Math.floor(rand(1, 3))) {
        const chunk = prompt.slice(i, i + 2);
        document.execCommand("insertText", false, chunk);
        await sleep(rand(35, 110));
      }
    }

    await sleep(rand(450, 1250)); // Пауза проверки текста перед отправкой
    const sendBtn =
      document.querySelector("button[data-testid='send-button']") ||
      document.querySelector("button[aria-label*='Submit']") ||
      document.querySelector("button[aria-label*='Send']");
    if (!sendBtn || sendBtn.disabled) {
      throw { code: -32004, message: `Send button unavailable for ${provider}` };
    }
    await humanClick(sendBtn);
  }

  function emitToBridge(method, params) {
    window.postMessage({ source: "OBSCURA_MAIN", method, params }, window.location.origin);
  }

  window.addEventListener("message", async (ev) => {
    if (ev.source !== window || ev.data?.source !== "OBSCURA_ISOLATED") return;
    const { id, method, params } = ev.data;
    if (method === "prompt.execute") {
      try {
        activeStreamId = params.stream_id;
        startAntiThrottleAudio();
        await humanInputAndSubmit(params.prompt, params.provider);
        window.postMessage({ source: "OBSCURA_MAIN_ACK", id, result: { accepted: true, stream_id: params.stream_id } }, window.location.origin);
      } catch (err) {
        activeStreamId = null;
        stopAntiThrottleAudio();
        window.postMessage({ source: "OBSCURA_MAIN_ACK", id, error: err }, window.location.origin);
      }
    }
  });
})();

6. Контракт Lean MCP (режимы concept, plan, execute, debug, dialog)

В дополнение к базовым инструментам concept_list, concept_get, concept_save, research_query, research_status, добавляется инструмент независимого ревью через ChatGPT Web Instant:   
Gate 5 Checklist.mdЕщё 1
Инструмент MCP	Режимы	Назначение и бюджет
research_query	concept, plan	mode="concept" (кэш search_cache + Perplexity Pro) или mode="deep" (фоновый AsyncJob с фокусом internet по умолчанию)
research_status	concept, plan	Опрос статуса и результата async_jobs по job_id
concept_save	concept	Сохранение ревизии по slug с проверкой expected_revision (CONCEPT_REVISION_CONFLICT)
review_diff	execute, debug, dialog	

Бесплатное «второе мнение» от ChatGPT Web Instant по git diff + контракту L1 до запуска gate_blast
Gate 5 Checklist.mdЕщё 2
7. Сквозной сценарий верификации (demo_phase5_obscura_v2.py)

Скрипт запускает реальный SqliteWriterThread + SqliteReadPool на временном файле state.db и проверяет все исправленные механизмы без заглушек базы данных.
Python

# demo_phase5_obscura_v2.py
import asyncio
import json
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from aconsole.infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from aconsole.infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread, SqlWriteOperation
from aconsole.infrastructure.research.human_pacer import HumanPacer, PacerConfig
from aconsole.infrastructure.research.obscura_bridge_dispatcher import ObscuraBridgeDispatcher
from aconsole.infrastructure.security.secret_redactor import SecretRedactor
from aconsole.application.services.concept_research_manager import ConceptResearchManager
from aconsole.application.services.cross_provider_delta_sync import CrossProviderDeltaSync
from aconsole.application.services.instant_worker_service import InstantWorkerService
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_code import ErrorCode

DDL_PHASE5_V2 = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
CREATE TABLE concept_documents (
    slug TEXT PRIMARY KEY, project_id TEXT NOT NULL, title TEXT NOT NULL,
    status TEXT NOT NULL, current_revision INTEGER NOT NULL DEFAULT 1,
    created_at_epoch_ms INTEGER NOT NULL, updated_at_epoch_ms INTEGER NOT NULL
) STRICT;
CREATE TABLE concept_revisions (
    revision_id TEXT PRIMARY KEY, concept_slug TEXT NOT NULL REFERENCES concept_documents(slug),
    revision_num INTEGER NOT NULL, research_mode TEXT NOT NULL, summary TEXT NOT NULL,
    markdown_content TEXT NOT NULL, sources_json TEXT NOT NULL, author_role TEXT NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL, UNIQUE(concept_slug, revision_num)
) STRICT;
CREATE TABLE search_cache (
    request_hash TEXT PRIMARY KEY, query_text TEXT NOT NULL, focus_mode TEXT NOT NULL,
    response_markdown TEXT NOT NULL, sources_json TEXT NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL, ttl_seconds INTEGER NOT NULL DEFAULT 86400
) STRICT;
CREATE TABLE async_jobs (
    job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT, status TEXT NOT NULL,
    progress_pct INTEGER NOT NULL, stage_label TEXT NOT NULL, result_json TEXT,
    error_json TEXT, created_at_epoch_ms INTEGER NOT NULL, updated_at_epoch_ms INTEGER NOT NULL
) STRICT;
CREATE TABLE session_messages (
    msg_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, parent_msg_id TEXT,
    role TEXT NOT NULL, provider TEXT NOT NULL, compact_summary TEXT NOT NULL,
    created_at_epoch_ms INTEGER NOT NULL
) STRICT;
CREATE TABLE obscura_remote_threads (
    local_session_id TEXT NOT NULL, provider TEXT NOT NULL, remote_conversation_id TEXT NOT NULL,
    last_synced_local_msg_id TEXT, turn_count INTEGER NOT NULL DEFAULT 0,
    updated_at_epoch_ms INTEGER NOT NULL, PRIMARY KEY(local_session_id, provider)
) STRICT;
"""


class MockExtensionWS:
    def __init__(self, dispatcher: ObscuraBridgeDispatcher) -> None:
        self.dispatcher = dispatcher
        self.chatgpt_calls = 0

    async def send_text(self, data: str) -> None:
        msg = json.loads(data)
        method = msg.get("method")
        if method == "bridge.ping":
            return
        if method == "tab.ensure":
            await self.dispatcher.handle_incoming_message(
                json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"tab_id": 101, "status": "ready"}})
            )
            return
        if method == "prompt.execute":
            params = msg["params"]
            await self.dispatcher.handle_incoming_message(
                json.dumps({"jsonrpc": "2.0", "id": msg["id"], "result": {"accepted": True}})
            )
            asyncio.create_task(self._emit(params["provider"], params["stream_id"], params["prompt"]))

    async def _emit(self, provider: str, stream_id: str, prompt: str) -> None:
        await asyncio.sleep(0.02)
        if provider == "perplexity":
            delta = "## SQLite WAL Concurrency\nUse Single Writer thread with BEGIN IMMEDIATE."
            cits = [{"title": "SQLite WAL", "url": "https://sqlite.org/wal.html"}]
        else:
            self.chatgpt_calls += 1
            if "code review" in prompt.lower():
                delta = "VERDICT: OK"
            else:
                # Имитируем брак на 2 попытках для проверки Circuit Breaker
                delta = "<patch>def broken(: pass</patch>"
            cits = []

        await self.dispatcher.handle_incoming_message(
            json.dumps({"jsonrpc": "2.0", "method": "stream.chunk", "params": {"stream_id": stream_id, "delta": delta, "citations": cits}})
        )
        await self.dispatcher.handle_incoming_message(
            json.dumps({"jsonrpc": "2.0", "method": "stream.done", "params": {"stream_id": stream_id}})
        )


async def run_verification() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="aconsole_p5_v2_"))
    db_path = tmp / "state.db"
    (tmp / ".env").write_text("PROD_DB_PASS=SuperSecretValue999\n", encoding="utf-8")

    raw = sqlite3.connect(str(db_path))
    raw.executescript(DDL_PHASE5_V2)
    raw.close()

    writer = SqliteWriterThread(db_path)
    writer.start(asyncio.get_running_loop())
    reader = SqliteReadPool(db_path, max_connections=2)
    await reader.initialize()

    try:
        # 1. SecretRedactor (некавыченный ключ + значение из .env)
        for bad in ("API_KEY=plain_secret_value_123", "Check SuperSecretValue999 in logs"):
            try:
                SecretRedactor.assert_clean(bad, workspace_root=tmp)
                raise AssertionError(f"Secret passed: {bad}")
            except AconsoleError as err:
                assert err.code == ErrorCode.SECURITY_VIOLATION

        pacer = HumanPacer(PacerConfig(scale_factor=0.0))  # 0.0 для быстрого теста
        dispatcher = ObscuraBridgeDispatcher(pacer=pacer, workspace_root=tmp)
        ws = MockExtensionWS(dispatcher)
        dispatcher.register_client_connection(ws)

        mgr = ConceptResearchManager(reader=reader, writer=writer, dispatcher=dispatcher)

        # 2. Concept Search + кэш search_cache (0 сетевых вызовов при повторе)
        r1 = await mgr.search_concept("SQLite WAL concurrency patterns")
        r2 = await mgr.search_concept("  sqlite   wal concurrency patterns ")
        assert r1.from_cache is False and r2.from_cache is True
        assert r1.markdown == r2.markdown

        # 3. Оптимистичная блокировка expected_revision
        rev1 = await mgr.save_concept_revision("prj_1", "sqlite-wal", "WAL Guide", r1.markdown, r1.citations)
        assert rev1 == 1
        try:
            await mgr.save_concept_revision("prj_1", "sqlite-wal", "Stale", "x", [], expected_revision=0)
            raise AssertionError("Conflict was not caught")
        except AconsoleError as err:
            assert err.code == ErrorCode.CONCEPT_REVISION_CONFLICT

        # 4. AsyncJob Deep Research
        job_id = await mgr.start_deep_research_job("prj_1", "btrfs-cow", "Btrfs CoW", "Analyze reflink")
        await asyncio.sleep(0.15)
        job = await mgr.get_job_status(job_id)
        assert job["status"] == "succeeded" and job["progress_pct"] == 100

        # 5. Cross-Provider Delta Sync (Recursive CTE)
        now = int(time.time() * 1000)
        await writer.execute_write([
            SqlWriteOperation("INSERT INTO session_messages VALUES ('m1','s1',NULL,'user','claude','Init auth',:t)", {"t": now}),
            SqlWriteOperation("INSERT INTO session_messages VALUES ('m2','s1','m1','assistant','claude','Created IAuthPort',:t)", {"t": now}),
            SqlWriteOperation("INSERT INTO session_messages VALUES ('m3','s1','m2','assistant','opencode','Added unit tests',:t)", {"t": now}),
        ])
        delta_sync = CrossProviderDeltaSync(reader=reader, writer=writer, pacer=pacer)
        await delta_sync.commit_sync_state("s1", "chatgpt", "conv_remote_77", "m1", reset_turns=True)
        env = await delta_sync.prepare_prompt("s1", "chatgpt", "m3", "Review auth module")
        assert env.delta_messages_injected == 2 and "IAuthPort" in env.effective_prompt

        # 6. ChatGPT Instant Second Opinion + Circuit Breaker -> OpenCode Go
        instant = InstantWorkerService(dispatcher=dispatcher, max_instant_failures=2)
        verdict = await instant.review_diff_second_opinion("L1: WAL writer", "+conn.execute('BEGIN IMMEDIATE')")
        assert verdict.approved is True

        fb = await instant.execute_fallback_with_circuit_breaker(
            "Fix syntax",
            local_validator=lambda code: (False, "SyntaxError: invalid syntax"),
        )
        assert fb.handled_by == "escalated_opencode_go"
        print("[SUCCESS] Phase 5 v2 (Obscura + HumanPacer + Delta CTE + Circuit Breaker) verified.")
    finally:
        dispatcher.unregister_client_connection()
        writer.stop()
        await reader.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(run_verification())

Чеклист готовности Фазы 5 v2 (Gate 5 Criteria)

    [x] Модель $0 API: L0/L1 закреплены за Claude Pro / Codex Plus, массовые узлы L2 — за OpenCode Go (DeepSeek-V4.1-Flash), исследования — за Perplexity Pro, а ChatGPT Web Instant — за review_diff и резервным фоллбэком.

    [x] Человекоподобный байпас: MV3-драйвер воспроизводит PointerEvent → Focus → Paste/Typing → Randomized Click, перехватывает ответы через window.fetch в MAIN world, защищает вкладку тихим AudioContext, соблюдает лог-нормальные паузы HumanPacer и ротирует треды каждые 4–6 ходов (без headless-костылей).

    [x] Единое хранилище и коды AIP-193: DDL выровнен под Gate 2 (STRICT, epoch_ms, SqliteWriterThread + SqliteReadPool, кэш search_cache + FTS5, async_jobs), коды ошибок синхронизированы с Gate 0.

    [x] Закрыты баги черновика: исправлены row["current_revision"], утечка _pending_rpc, регулярки SecretRedactor (+ .env), реализованы expected_revision, CrossProviderDeltaSync (Recursive CTE) и CircuitBreaker с эскалацией в OpenCode Go.   
    Gate 5 Checklist.mdЕщё 3
