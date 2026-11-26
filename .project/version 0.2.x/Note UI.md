Мастер-спецификация AConsole 0.2.x: Архитектурный манифест, логика, экраны и эталонный код (Python 3.15t + Pure Vite/TypeScript)
ЧАСТЬ I. АРХИТЕКТУРНЫЙ МАНИФЕСТ
1. Миссия и фундаментальные принципы

AConsole 0.2.x — детерминированный локальный оркестратор мультиагентной разработки для Linux с нулевым расходом pay-as-you-go API, построенный на связке единого демона aconsoled (Python 3.15t, Free-Threaded / nogil) и веб-оболочки на чистом Vite + Strict TypeScript (.ts only, 0 % JS/JSX/TSX) внутри тонкого нативного Linux-контейнера (WebKitGTK / Tauri, decorations: false).   
Gate 3 Checklist.mdЕщё 1

    Отказ от трёхпроцессного «зоопарка»: полностью удалены GTK 4 / PyGObject / VTE (несовместимые с nogil), второй интерпретатор Python с GIL, внешний процесс aconsole-pty (sidecar), VSIX-мост Code OSS и 30 мёртвых RPC-методов.   
    Gate 3 Checklist.mdЕщё 1

    Чистая архитектура + C# MVP + микромодульность: жёсткое направление зависимостей внутрь (presentation → infrastructure → application → domain → core), контролируемое import-linter; правило «1 файл = 1 публичный класс / 1 сценарий, ≤ 200 строк»; basedpyright --level all для Python и strict + allowJs: false + check_no_js.py для всего TypeScript-контура.   
    Gate 1 Definition.mdЕщё 1

    Модель $0 API (утилизация 4 плоских подписок):

        Claude Pro ($20) и Codex Plus ($20) — архитектура (L0 → L1), кросс-модульный рефакторинг (4+ файлов) и сложная отладка гонок.

        OpenCode Go (DeepSeek-V4.1-Flash) — основной параллельный двигатель листовых узлов L2 (реализация по контракту, юнит-тесты, миграции, парсинг логов) через opencode serve + attach + SSE /event + OPENCODE_CONFIG_CONTENT.

        Perplexity Pro (через Obscura MV3) — контур исследований (concept и фоновый deep_research) с двухуровневым кэшем (search_cache + FTS5) и реестром концепций slug.   
        Gate 5 Checklist.mdЕщё 1

        ChatGPT Web Instant (GPT-6 Sol, входит в Codex Plus, через Obscura MV3) — бесплатное независимое ревью диффов (review_diff / Second Opinion) до запуска gate_blast и аварийный резерв с CircuitBreaker и человекоподобным байпасом (HumanPacer + HumanInputSimulator + перехват window.fetch).   
        Note Gate Perplexity (ChatGPT Instant).md

    Закрытие всех P1-долгов прототипа 0.1.5+a:

        TD-SEC-7: fail-closed аудит podman inspect (запрет старта при монтировании $HOME, .ssh, D-Bus, settings.db/state.db).   
        Gate 4 Checklist.md

        TD-SEC-11 / 13: TrustedGitRunner со снимком конфигурации (-c core.hooksPath=/dev/null, GIT_CONFIG_GLOBAL=/dev/null).   
        Gate 4 Checklist.md

        TD-GATE-1: IndependentGateVerifier клонирует проверяемый commit_oid в изолированный tmpfs вне каталога агента.   
        Gate 4 Checklist.md

        TD-HDG-RECOVERY-1: легальные терминальные выходы человека при исчерпании 4 попыток — acceptCommit → accepted и replaceNode → superseded (не расходует лимит роста +20%).   
        Gate 6 Criteria.md

        TD-HDG-RECEIPT-1: расчёт state_hash квитанции ворот строго исключает объявленные artifact_paths.

        TD-HDG-MEM-1: удаление произвольного порога 120 МиБ, внедрение встроенного профилировщика Python 3.15t Tachyon (profiling.sampling) и детектора монотонного роста памяти tracemalloc.   
        Gate 0 Checklist.md

        UI-24: блокировка всех кнопок карточки согласования при истечении 540 с и запоминание сессионных правил как для Allow, так и для Deny.

2. Топология слоёв и эшелоны ленивой загрузки (E0–E3)
Plaintext

src/aconsole/                                  ui/ (Vite + Strict TS, 0% JS)
├── core/         # AIP-193 errors, UUIDv7     ├── tsconfig.json (allowJs: false)
├── domain/       # 0 внешних импортов         ├── vite.config.ts
│   ├── enums/    # Единые статусы/роли        └── src/
│   ├── entities/ # 5 канонических FSM             ├── contracts/   # Типы экранов и RPC
│   ├── graph/    # Tarjan, Kahn, CritPath DP      ├── transport/   # WS + binary PTY
│   ├── policies/ # ScopePolicy, QuotaPolicy       ├── store/       # serverState / uiState
│   └── quality/  # ActionableFinding              ├── presenters/  # MVP Presenters
├── application/  # Use Cases, inbound/outbound    └── views/       # Passive DOM + xterm.js
├── infrastructure/# SQLite, PTY, Git, bwrap,
│                  # Obscura, OpenCode, Tachyon obscura-ext/ (Vite + Strict TS, MV3)
├── presentation/ # WebSocketGateway, LeanMCP,  ├── tsconfig.json (types: ["chrome-types"])
│                 # HookIngestRouter, Presenters├── vite.config.ts
└── bootstrap/    # Composition Root            └── src/{contracts,background,contentBridge,pageDriver}.ts

Эшелон	Состав подсистем	Момент загрузки	Выгрузка / Idle-политика
E0 (Старт < 150 мс)	core/*, ILogger, settings.db (SQLCipher — только реестр проектов), EventRing, WebSocketGateway, SidebarPresenter	Сразу при старте aconsoled	Живёт до остановки демона
E1 (Проект)	Проектная state.db + SqliteWriterThread + SqliteReadPool, cache.db (tmpfs), TrustedGitRunner	Выбор активного проекта или наличие живой вкладки	Неактивный проект с 0 живых вкладок > 5 мин → закрытие Writer/пула и выгрузка графа из RAM
E2 (On-Demand)	Alembic (только если PRAGMA user_version < HEAD), конкретный CLI-адаптер, PtyManager, /mcp, экранные Presenters, провайдеры качества под активный стек, ObscuraBridge	Строго при первом вызове	Alembic освобождается сразу; буферы AsyncJob очищаются по завершении
E3 (Разовые)	profiling.sampling (Tachyon), tracemalloc, валидатор PNG, CiParityService, devtools-экстракторы C#/Rust/TS/C++	Явный запуск пользователем или MCP	Не кэшируются в RAM после завершения
ЧАСТЬ II. ИНЖЕНЕРНАЯ ЛОГИКА И ПРОТОКОЛЫ
1. Пять доменных конечных автоматов и алгоритмы H-DAG

    WorkSession: единственный владелец worktree_path (таблица workspaces удалена). Инвариант единственного писателя (writer_tab_id): второй агент обязан выполнить handoff (с очисткой сирот по ACONSOLE_TAB) либо стартовать как isolated-воркер с двухфазной интеграцией integratePreview → confirm_token → integrate (MERGE_PREVIEW_STALE).

    PlanTopology: draft → frozen → completed | aborted. Атомарный freeze(HUMAN) проверяет отсутствие циклов (Colored DFS / Tarjan O(∣V∣+∣E∣)
    O(∣V∣+∣E∣)), вызывает ScopePolicy.validate_node_contract() (вложенность scope_contains(L0, L1), наличие 5 argv format/fix/lint/types/tests на L0), фиксирует baseline_nodes, contract_sha256 и gates_sha256. Замена узла (replaceNode) не тратит лимит роста +20%.   
    Gate 6 Criteria.md

    PlanNode: монотонный счётчик аренды fence защищает от split-brain (LEASE_STALE_FENCE), а ScopePolicy.paths_overlap запрещает параллельный захват пересекающихся файловых контуров. Послойный алгоритм Кана определяет готовые слои, а обратное ДП ранжирует очередь plan_ready по критическому пути:
    Priority(v)=LongestPathToSink(v)+0.1⋅fan_out(v)+0.01⋅AgeDays(v)
    Priority(v)=LongestPathToSink(v)+0.1⋅fan_out(v)+0.01⋅AgeDays(v)


    При attempts_used == 4 узел уходит в blocked, откуда человек выходит через acceptCommit → accepted или replaceNode → superseded.   
    Gate 6 Criteria.md

    NodeAttempt + StateBlock: детерминированный курсор L2 (spec → patch → test → verify → None; при attempt_no > 1 шаг spec пропускается), криптоцепочка хэшей prev_block_hash и расчёт compute_state_hash() без artifact_paths (TD-HDG-RECEIPT-1).   
    Gate 6 Criteria.md

    ApprovalRecord: удержание PermissionRequest строго <= 540 с (ниже таймаута хука 600 с), проверка nonce, запоминание сессионных правил вкладки для обоих решений (Allow и Deny), ручной сброс RELEASE_TO_NATIVE и автоматический fail-to-native (200 {}) при таймауте.   
    Gate 3 Checklist.md

2. Трёхконтурное хранилище на чистом SQL, телеметрия и квоты

    Контур 1 (settings.db, SQLCipher, E0): system_settings, projects_registry, agent_profiles, runtime_targets, quota_snapshots.

    Контур 2 (projects/<id>/state.db, SQLite WAL, E1): STRICT-таблицы с INTEGER (*_epoch_ms) для всех доменов: work_sessions, handovers, plan_topologies, plan_nodes, plan_edges, node_attempts, node_step_blocks, gate_receipts, plan_inbox, approvals, session_approval_rules, concept_documents, concept_revisions, concept_links, search_cache + search_cache_fts, async_jobs, session_messages, obscura_remote_threads, token_usage_events, code_files, code_symbols, code_edges, files_fts, kb_nodes, kb_edges, quality_runs.   
    Gate 5 Checklist.mdЕщё 1

    Контур 3 (cache.db, tmpfs в $XDG_RUNTIME_DIR, потолок 64 МиБ): ast_skeleton_cache, direction_prefix_cache, delivered_prefix_registry, linter_cache.   
    Gate 7 Criteria.mdЕщё 1

    Потокобезопасность Python 3.15t: SqliteWriterThread использует стандартную потокобезопасную queue.Queue (не asyncio.Queue!), собирает пачки до 50 операций в BEGIN IMMEDIATE ... COMMIT, включает PRAGMA synchronous = FULL для критических переходов аренды и явно пробрасывает ошибки обратно в Future без молчаливых потерь.

    TokenTelemetryService + QuotaPolicy: идемпотентная запись INSERT OR IGNORE по event_fingerprint = SHA256(tab_id|source|turn_key|model) исключает задвоения; при достижении >= 95% окна Claude/Codex QuotaPolicy автоматически перенаправляет листовые L2-задачи на OpenCode Go (DeepSeek-V4.1-Flash) или резервный ChatGPT Web Instant.

3. Транспортный шлюз, PTY, Lean MCP и контекстная диета step_begin

    Единый WebSocket (/ws): текстовые кадры несут JSON-RPC 2.0 (~38 методов, 0 мёртвых) и дельты EventRing(4096) (seq, events.catchup, RESYNC_REQUIRED), а сырой вывод/ввод терминала идёт бинарными кадрами [0x01/0x02][16B UUID][bytes] с пакетным коалесингом (16 мс или 32 КиБ) строго мимо EventRing.   
    Gate 9 Criteria.mdЕщё 1

    PtyManager без os.fork(): дочерние процессы порождаются через asyncio.create_subprocess_exec(..., start_new_session=True) (исключает deadlock в многопоточном 3.15t), хранят последние 2 МиБ вывода в TerminalRingBuffer, помечаются ACONSOLE_TAB и не получают SIGHUP при закрытии вкладки браузера.   
    Gate 9 Criteria.mdЕщё 1

    5 декларативных режимов Lean MCP (<= 6 КиБ схем после lean_schema):

        concept (10 инструментов): RO для кода, запись только в concept_save, research_query/status.

        plan (11 инструментов): запись в plan_save (draft) + Perplexity Research.

        execute (14 инструментов): строго paths узла L1 (node_claim, step_begin/submit/reset, gate_blast, code_lint, ci_run, review_diff).

        debug (11 инструментов): свободные правки + code_profile (Tachyon) + ci_run + review_diff.

        dialog (9 инструментов): свободный диалог без L2-конвейера.   
        Gate 3 Checklist.md

    Контекстный конвейер step_begin (90%+ попадание в KV-кэш):

        Градиентное сжатие LOD: d=0 полный код (<= 24 КиБ), d=1 AST-скелеты без тел (..., экономия 75–85%), d=2..3 сводка вызовов, d>=4 отсечка.

        Двойное хэширование (body_hash vs interface_hash): внутренние правки без смены сигнатур не инвалидируют кэш соседей.

        Канонический порядок блоков: [prefix_sha256] → [direction_prefix (опускается при повторе)] → [contract L1] → [skeletons d=1] → [handoff <= 1600 Б] → [file_slice d=0] → [LEASE TAIL (lease_id, fence, expires_at строго в самом конце)].
        Gate 7 Criteria.md

4. Контур безопасности, Shadow Git, Obscura v2 и слой качества (Фаза 8)

    Shadow Git + Btrfs CoW: снимки пишутся в refs/aconsole/checkpoints/<session>/<turn> через приватный GIT_INDEX_FILE (write-tree + commit-tree + update-ref) за <= 5 мс без сдвига пользовательской ветки, плюс cp --reflink=always для неотслеживаемых артефактов на Btrfs.   
    Gate 4 Checklist.md

    Obscura v2 (живой браузер без curl_cffi и без headless):

        SecretRedactor (Fail-Closed: кавыченные/некавыченные ключи + литеральные значения из локального .env).

        HumanPacer (лог-нормальные паузы 3.5–8.5 с / 9–22 с, ротация треда ChatGPT каждые 4–6 ходов, потолок <= 40K токенов, Quiet Hours).

        CrossProviderDeltaSync (Recursive CTE по session_messages склеивает пропущенные ходы других агентов).

        MV3-драйвер (pageDriver.ts в MAIN world): имитация наведения/фокуса/вставки ClipboardEvent('paste') / неравномерного набора / клика со смещением ±25%, перехват window.fetch (response.clone().body), тихий AudioContext против заморозки фоновой вкладки, передача капчи -32002 на 1 клик пользователю.

    Полиглотное качество (PolyglotQualityEngine) + Tachyon + CodeGraph + Obsidian Canvas 1.0:

        Волна 1: Python (ruff, pylint, basedpyright --level all, bandit, radon, import-linter, GranularityProvider), TypeScript (tsc --noEmit --strict, eslint, dependency-cruiser), CSS/HTML (stylelint, html-validate, WCAG AA). Волна 2: C#, Rust, C++.

        Все статические анализаторы работают внутри BwrapConfinementRunner (--ro-bind, --unshare-all, --cap-drop ALL); ошибки сжимаются в каскадный ActionableFinding[] (syntax → typing → security → arch → complexity → lint, макс. 3 примера на правило).

        Единый манифест .aconsole/ci.toml исполняется и локально (CiParityService), и в GitHub Actions.

        TachyonProfilerService запускает sys.executable -m profiling.sampling attach (cpu vs wall + dump) тем же бинарником python3.15t; CodeGraphService грузит JSON из devtools и считает Blast Radius глубиной 1..3 хопа через Recursive CTE; ObsidianCanvasExporter атомарно выгружает L0/L1 и концепции в JSON Canvas 1.0 с подавлением эха по blake2b.   
        Gate 0 Checklist.md

ЧАСТЬ III. СХЕМЫ И ОПИСАНИЕ ВСЕХ ЭКРАНОВ
Законы интерфейса и раскладка окна

    Правая рабочая область занимает 100 % высоты окна (y = 0). Верхняя полоса 40px в покое прозрачна, при скролле включает Liquid Glass (blur(14px)). Системные кнопки окна расставляются по org.gnome.desktop.wm.preferences button-layout.

    Кнопка скрытия сайдбара [◫] (Ctrl+B) жёстко закреплена на y = 0 и не сдвигается уведомлениями.

    Нет кнопки «К терминалу»: возврат к агенту идёт кликом по сессии в левой колонке или повторным кликом по активному пункту нижнего селектора.

    У всех 5 функциональных экранов максимум одна строка инструментов (44px), а инспектор деталей всегда открывается справа (340–360px со скроллом).

    Глобальный синий баннер удалён: пороги квот светятся локальным ⚠ у строки лимита/сессии, системные сбои приходят закрываемым тостом Liquid Glass (top: 48px; right: 16px).

Экран 0. Главный каркас (Левая колонка из 6 зон + Правая область)
Plaintext

┌────────────────────────────────────┬──────────────────────────────────────────────────────┐
│ [×]                   [+] [🔍] [⚙] │ [◫]  Задача · Сессия · ветка · режим       [↓] [⤢]  │ ← 40px (CSD)
├────────────────────────────────────┤──────────────────────────────────────────────────────┤
│ [▼ sp_aconsole_prototype  ●2] [•••]│                                                      │ ← 2. Проект + бейдж др.
├────────────────────────────────────┤                                                      │
│ ▾ Новая задача        [main]   [+] │                                                      │ ← 3. WorkSession (flex:1)
│  ┃ [CL] Версия 0.2.0           [⋮] │                                                      │
│  ┃      ● Работает · Sonnet 4.6    │                  ПРАВАЯ ОБЛАСТЬ                      │
│  ┃      ctx 37% · 1.5M  [UI | >_]  │                (full-height, 100%)                   │
│                                    │                                                      │
│ ▾ Реализация L2      [ac/l2]   [+] │   • Активная сессия: Stream UI / >_ PTY / Ошибка     │
│    [OC] Узел CORE-4 (Go)       [⋮] │     (+ плавающий Approval Overlay без SIGWINCH)      │
│         ● Работает · DeepSeek V4.1 │   • Или один из 5 экранов:                           │
│    [CU] Архитектура UI      ⚠  [⋮] │     План | Diff | Конц | Токен | Инд                 │
│         ◌ Завершён · 14 мин назад  │   • Или экран [⚙] Настройки (7 разделов)             │
│         ▸ Архив (3 завершённых)    │                                                      │
├────────────────────────────────────┤                                                      │
│ ПЛАН · v0.2 Core          [frozen] │                                                      │ ← 4. Карточка Плана
│ ██████████░░░░░  12/18 · ⚠1 блок   │                                                      │
├────────────────────────────────────┤                                                      │
│ ЛИМИТЫ                         [↻] │                                                      │ ← 5. Карточка Лимитов
│ Claude  5ч  ███░░░░░░░ 32%  3:40   │                                                      │
│ Codex   5ч  ░░░░░░░░░░  0%  4:58   │                                                      │
│        ⚠7д  █████████▌ 95%  8:25   │                                                      │
│ OC Go   ⚡  активен (DeepSeek)      │                                                      │
├────────────────────────────────────┤                                                      │
│ ╭────────────────────────────────╮ │                                                      │ ← 6. Liquid Glass селектор
│ │ [План] Diff  Конц  Токен  Инд  │ │                                                      │
│ ╰────────────────────────────────╯ │                                                      │
└────────────────────────────────────┴──────────────────────────────────────────────────────┘

Экран Агента: Stream UI / >_ PTY + Approval Overlay + Карточки сбоев
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  Новая задача · Версия 0.2.0 · main · Диалог · Podman ✓ · hooks           [↓] [⤢] │ ← 40px Liquid Glass
├────────────────────────────────────────────────────────────────────────────────────────┤
│         ╭───────────────────────── max-width: 920px ─────────────────────────╮         │
│         │  CLAUDE · Sonnet 4.6                                               │         │
│         │  ▸ Размышления · 3.4 с                                             │         │ ← Свёрнуто по умолчанию
│         │  ▸ Прочитано 4 файла (sqlite_writer.py, read_pool.py, ...)         │         │ ← Группировка RO-вызовов
│         │  ┌─ ✎ Edit · persistence/sqlite_writer.py (+42 -18) ─────────────┐ │         │ ← Раскрытый Diff: 100%
│         │  │ - self._queue = asyncio.Queue()  /  + self._queue = Queue()   │ │         │
│         │  └───────────────────────────────────────────────────────────────┘ │         │
│         │  ┌─ $_ pytest tests/unit/test_writer.py ────────── ✓ 0 · 0.84 с ▸ ─┐         │
│         │  ──── ● Чекпоинт #14 · 2 файла (+48 -18) · [Diff] [Откат] ──────── │         │
│         ╰────────────────────────────────────────────────────────────────────╯         │
│         ╭────────────────── Approval Overlay (Liquid Glass) ─────────────────╮         │ ← position: absolute
│         │ ⚠ Bash [destructive]                   ◀ 1/2 ▶ [+1 др.]   08:42    │         │   (не ресайзит xterm.js!)
│         │   rm -rf ./tmp_build_cache · [Причина отказа (до 4000 симв.)...  ] │         │
│         │   [ ] Запомнить для сессии (Allow/Deny) · активные правила: 2 ▾    │         │
│         │   [Разрешить (500мс) (a)]    [Отклонить (d)]    [В терминал]       │         │
│         ╰────────────────────────────────────────────────────────────────────╯         │
│         ╭────────────────────── Liquid Glass Composer ───────────────────────╮         │
│         │ [📎 trace_01.png ×]  Написать агенту или / для команд...           │         │ ← PNG -> .aconsole/clipboard/
│         │ ✎ владеет worktree · ctx 37% · +4.2k tok         [■ Стоп] [↵ Отпр] │         │
│         ╰────────────────────────────────────────────────────────────────────╯         │
└────────────────────────────────────────────────────────────────────────────────────────┘

    В режиме >_ PTY фон терминала тянется до y = 0, viewport xterm.js начинается с y = 38px.

    При ошибках (WORKTREE_BUSY, осиротевший процесс ACONSOLE_TAB, ISOLATION_VIOLATION, POLICY_UNSUPPORTED, AGENT_SLOT_LIMIT, GIT_COMMAND_FAILED) по центру выводится карточка с прямыми действиями ([Передать каталог (Handoff)], [Открыть изолированно], [Остановить процесс и забрать каталог], [Перепроверить] — без кнопки игнорирования для TD-SEC-7).

Пять функциональных экранов правой области + Настройки
1. План (H-DAG: Дорожки L0/L1, Focus & Trace, Правый инспектор)
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  План · AConsole 0.2.0  [frozen] · 12/18                                  [↓] [⤢] │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ [Потоки | Таблица]  [Фильтр: Все ▾]  [⚠ Входящие (2)]       [Заморозить / + Узел]      │ ← 44px
├───────────────────────────────────────────────────┬────────────────────────────────────┤
│  Слой 1            Слой 2             Слой 3      │  PL-3 · API реестра            [×] │ ← Инспектор 360px
│  ┌─ AN · Изоляция ─────────────────────────────┐  │  ● Заблокирован · Попытка 4/4      │
│  │ [✓ AN-1] ───► [✓ AN-2] ───► [○ AN-3]        │  │  Зависит: PL-2 · Блокирует: UX-1   │
│  └─────────────────────────────────────────────┘  │  Модель: [▼ OpenCode Go·DeepSeek]  │
│  ┌─ PL · План ─────────────────────────────────┐  │  Вердикт: AssertionError 409 ...   │
│  │ [✓ PL-1] ───► [✓ PL-2] ───► [⚠ PL-3 4/4]    │  │  [Принять коммит (accepted)]       │ ← TD-HDG-RECOVERY-1
│  └─────────────────────────────────────────────┘  │  [Заменить узел (superseded 0/4)]  │
│  ┌─ MC · MCP / Obscura ────────────────────────┐  │  [Вернуть в очередь] [Отменить]    │
│  │ [✓ MC-1] ───► [● MC-2] ───► [◌ MC-3 accpt]  │  │  ▸ Попытка 4 · 38k tok · ✕ Blast   │
│  └─────────────────────────────────────────────┘  │  [Открыть сессию агента →]         │
└───────────────────────────────────────────────────┴────────────────────────────────────┘

2. Diff (Изменения, Чекпоинты, Воркер и Second Opinion)
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  Изменения · Реализация L2 (ac/l2 → main)                                 [↓] [⤢] │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ [Изменения (5) | Чекпоинты (20)] [Источник: Рабочее дерево ▾] [✦ Review Diff] [↻][•••] │ ← 44px
├──────────────────────────────┬─────────────────────────────────────────────────────────┤
│ ИЗМЕНЁННЫЕ ФАЙЛЫ             │  src/aconsole/domain/entities/plan_node.py     +24  -8   │
│  [✓] M  plan_node.py   +24-8 │  [Unified | Split]                     [Откатить файл]  │
│  [✓] M  node_attempt.py +6-2 │  @@ -112,7 +112,13 @@ class PlanNode: ...               │
│  [ ] M  wsClient.ts    +14-4 │                                                         │
│  (Чекпоинты: #20 OC Go +18-6 │  ┌─ Second Opinion (ChatGPT Web Instant · $0) ────────┐ │
│   -> [Откатить к снимку])    │  │ ✓ VERDICT: OK · Контракт L1 соблюдён               │ │
│ [Сообщение коммита...]       │  └────────────────────────────────────────────────────┘ │
│ [Коммит (2 файла)]           │                                                         │
├──────────────────────────────┴─────────────────────────────────────────────────────────┤
│ ★ Изолированный воркер готов (+44 -14) · [Принять работу в задачу] [Удалить worktree]  │
└────────────────────────────────────────────────────────────────────────────────────────┘

3. Конц (Концепции slug & Perplexity Pro)
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  Концепции и Research · sp_aconsole_prototype  [Obscura MV3 ●]            [↓] [⤢] │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ [🔍 Запрос в Perplexity Pro...           ] [Концепция ▾] [✦ Исследовать]  [+ Вручную] │ ← 44px
├──────────────────────────────┬─────────────────────────────────────────────────────────┤
│ ┃ ● trusted-git-snapshot  r3 │  trusted-git-snapshot                     [rev 3 ▾]     │
│ ┃   Связи: AN-1, AN-2        │  Связи: [AN-1 ×] [AN-2 ×]     [+ Привязать к узлу]      │
│   ◌ pty-in-daemon         r2 │  [Просмотр | Редактировать Markdown]                    │
│   ⏳ Deep Research (62%)...  │  ## Суть решения ...                                    │
│     «Tachyon profiler 3.15t» │  ## Источники (Perplexity): [1] git-scm.com ...         │
│     [Отменить]               │  [Включить в direction_prefix] [Создать узел L0/L1]     │
└──────────────────────────────┴─────────────────────────────────────────────────────────┘

4. Токен (Статистика токенов в 4 срезах и Подписки)
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  Статистика токенов и лимиты · sp_aconsole_prototype                      [↓] [⤢] │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ [Проект | По задачам | По сессиям | Все проекты]       [7д | 30д | Всё]          [↻]   │ ← 44px
├───────────────────────────────────────────────────┬────────────────────────────────────┤
│ [544.0M ток] [Кэш 94.8% ▲] [MCP 1.4МБ] [~1.8x]    │  ПОДПИСКИ ($0 API)                 │
│ Стековый график по дням/моделям (sonnet/deepseek) │  • Claude Pro   5ч 32% · 7д 48%    │
│ ▾ Новая задача (434M · кэш 98.5%)                 │  • Codex Plus  ⚠7д 95% · Instant ∞ │
│    • PL-3 (попытки 1..4) 148M · ⚠ перерасход      │  • OpenCode Go ⚡ активна (L2)     │
│ ▸ Реализация L2 · OC Go (82.4M · кэш 91.2%)       │  • Perplexity Pro  24 / 300 Pro    │
└───────────────────────────────────────────────────┴────────────────────────────────────┘

5. Инд (CodeGraph, Полиглотный линтер bwrap, Tachyon, Локальный CI)
Plaintext

┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [◫]  Индекс и анализ · sp_aconsole_prototype (Python, TS, CSS)                [↓] [⤢] │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ [🔍 Символ/файл...] [Граф модулей | Проверки | Профиль и утечки | Локальный CI] [▶ CI]│ ← 44px
├───────────────────────────────────────────────────┬────────────────────────────────────┤
│  Кластерный граф слоёв (CodeGraph)                │  ИНСПЕКТОР МОДУЛЯ (360px)      [×] │
│  [domain/] ◄── [application/tabs.py] ──► [infra/] │  184 строки · CC: 12 · hash 8f3a19 │
│  (Реж.2: ActionableFinding[] bwrap RO)            │  ✕ typing L42: reportUnknownParam  │
│  (Реж.3: Tachyon cpu/wall Flamegraph + leaks)     │  Tachyon: CPU 14% · Wall 38% Lock! │
│  (Реж.4: Стадии .aconsole/ci.toml + push gate)    │  [Blast Radius 1..3] [В чат →]     │
└───────────────────────────────────────────────────┴────────────────────────────────────┘

6. Настройки (7 разделов) + 4 модальных экрана (Liquid Glass)

    Настройки (Ctrl+,, переключатель Глобальные | Проект): (1) Общие и пути worktrees_dir / vault_path / CSD; (2) Среды и CLI (Podman fail-closed vs Host, лимиты слотов per-CLI, devtools/bwrap); (3) Логика плана (глубина графа, max_attempts, +20%, последовательно/параллельно, матрица моделей с OpenCode Go); (4) Кэширование (cache.db + step_begin + порог cache_read_pct); (5) Согласования (inline/native, 540 с, Allowlist v2); (6) Research и Индекс (мост Obscura MV3, HumanPacer, Quiet Hours, языки codegraph_languages); (7) Лимиты, keymap_overrides, здоровье демона ([Остановить всех агентов]).

    Модал [+] (Ctrl+N): вкладки [Новая задача | В существующую], 5 режимов Lean MCP (Диалог / Концепция / План / Исполнение / Debug), 4 честные карточки агентов (Claude / Codex / OpenCode Go / Cursor) с предстартовой валидацией изоляции/политики/слотов, выбор модели на первом плане, свёрнутый блок ▸ Дополнительно (путь, worktree, isolated, resume, >_ PTY).

    Палитра [🔍] (Ctrl+K / Ctrl+Shift+P): локальный поиск (< 16 мс, ru↔en, история в localStorage), фильтры @Задачи, #План, ?Концепции, >Команды, кросс-проектный переход и блок «Требуют внимания» при пустом вводе.

    «Добавить проект» и 2-шаговый Onboarding: сухая проверка пути (project.probePath → git root / стеки / PATH_NOT_ALLOWED), шаг 1 env.inspect (Podman + bwrap + Obscura MV3) → шаг 2 добавление первого проекта.

    Горячие клавиши: Ctrl+B (сайдбар), Ctrl+N (новая задача), Ctrl+K / Ctrl+Shift+P (палитра), Ctrl+, (настройки), Ctrl+Shift+T (Stream UI ↔ >_ PTY), Ctrl+Shift+Y (Approval Overlay: a/d/j/k), Ctrl+1..5 (селектор 5 экранов), Ctrl+Shift+C/V/F (буфер/PNG/поиск в PTY).

ЧАСТЬ IV. ЭТАЛОННЫЙ КОД (PYTHON 3.15t + PURE SQL + STRICT TYPESCRIPT ONLY)
1. Чистый Домен и алгоритмы (Python 3.15t, 0 внешних зависимостей)
Python

# src/aconsole/domain/enums/domain_enums.py
from __future__ import annotations

from enum import StrEnum


class ActorRole(StrEnum):
    HUMAN = "human"
    AGENT = "agent"
    SYSTEM = "system"


class SessionStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class TopologyPhase(StrEnum):
    DRAFT = "draft"
    FROZEN = "frozen"
    COMPLETED = "completed"
    ABORTED = "aborted"


class NodeStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    VERIFYING = "verifying"
    BLOCKED = "blocked"
    FAILED = "failed"
    DONE = "done"
    ACCEPTED = "accepted"      # TD-HDG-RECOVERY-1
    SUPERSEDED = "superseded"  # TD-HDG-RECOVERY-1
    CANCELLED = "cancelled"


class AttemptStatus(StrEnum):
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    ABANDONED = "abandoned"


class L2StepCursor(StrEnum):
    SPEC = "spec"
    PATCH = "patch"
    TEST = "test"
    VERIFY = "verify"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    RELEASED_TO_NATIVE = "released_to_native"


class ApprovalDecision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    TIMEOUT = "timeout"
    RELEASE_TO_NATIVE = "release_to_native"

Python

# src/aconsole/domain/entities/node_attempt.py
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Mapping, Sequence
from aconsole.domain.enums.domain_enums import AttemptStatus, L2StepCursor
from aconsole.domain.policies.scope_policy import ScopePolicy
from aconsole.core.errors.aconsole_error import AconsoleError
from aconsole.core.errors.error_category import ErrorCategory
from aconsole.core.errors.error_code import ErrorCode


@dataclass(frozen=True, slots=True)
class StateBlock:
    seq: int
    step: L2StepCursor
    prev_block_hash: str
    contract_sha256: str
    delta_sha256: str
    receipt_hash: str | None = None

    def block_hash(self) -> str:
        raw = f"{self.seq}|{self.step.value}|{self.prev_block_hash}|{self.contract_sha256}|{self.delta_sha256}|{self.receipt_hash or ''}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(slots=True)
class NodeAttempt:
    attempt_id: str
    node_id: str
    attempt_no: int
    base_oid: str
    contract_sha256: str
    status: AttemptStatus = AttemptStatus.RUNNING
    blocks: list[StateBlock] = field(default_factory=list)
    MAX_ATTEMPTS: int = 4

    def get_cursor(self) -> L2StepCursor | None:
        if self.status != AttemptStatus.RUNNING:
            return None
        done = {b.step for b in self.blocks}
        if self.attempt_no == 1 and L2StepCursor.SPEC not in done:
            return L2StepCursor.SPEC
        for step in (L2StepCursor.PATCH, L2StepCursor.TEST, L2StepCursor.VERIFY):
            if step not in done:
                return step
        return None

    def record_step(self, step: L2StepCursor, delta_sha256: str, receipt_hash: str | None = None) -> StateBlock:
        expected = self.get_cursor()
        if expected != step:
            raise AconsoleError(
                code=ErrorCode.NODE_TRANSITION_INVALID,
                category=ErrorCategory.DOMAIN,
                message=f"L2 step out of order: expected '{expected}', got '{step.value}'",
            )
        prev = self.blocks[-1].block_hash() if self.blocks else self.base_oid
        block = StateBlock(len(self.blocks) + 1, step, prev, self.contract_sha256, delta_sha256, receipt_hash)
        self.blocks.append(block)
        return block

    @staticmethod
    def compute_state_hash(changed_file_hashes: Mapping[str, str], artifact_paths: Sequence[str]) -> str:
        """TD-HDG-RECEIPT-1: исключает artifact_paths из state_hash квитанции ворот."""
        filtered = {
            path: digest
            for path, digest in changed_file_hashes.items()
            if not artifact_paths or not ScopePolicy.paths_overlap((path,), artifact_paths)
        }
        return hashlib.sha256(json.dumps(sorted(filtered.items()), separators=(",", ":")).encode("utf-8")).hexdigest()

2. Потокобезопасный Single Writer SQLite (Python 3.15t nogil)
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
    """Потокобезопасный батч-писатель SQLite на queue.Queue для Python 3.15t."""

    MAX_BATCH_SIZE: int = 50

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
        self._thread = threading.Thread(target=self._worker_loop, name=f"Writer-{self._db_path.name}", daemon=True)
        self._thread.start()

    def _worker_loop(self) -> None:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0, isolation_level=None, check_same_thread=True)
        if self._cipher_key_hex:
            conn.execute(f"PRAGMA key = \"x'{self._cipher_key_hex}'\";")
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")

        try:
            while True:
                first = self._queue.get()
                if first is None:
                    break
                batch = [first]
                full_sync = first.durable_full_sync
                while len(batch) < self.MAX_BATCH_SIZE:
                    try:
                        nxt = self._queue.get_nowait()
                        if nxt is None:
                            self._queue.put(None)
                            break
                        batch.append(nxt)
                        full_sync = full_sync or nxt.durable_full_sync
                    except queue.Empty:
                        break
                self._commit(conn, batch, full_sync)
        finally:
            conn.close()

    @staticmethod
    def _commit(conn: sqlite3.Connection, batch: list[_WriteBatchTask], full_sync: bool) -> None:
        try:
            if full_sync:
                conn.execute("PRAGMA synchronous = FULL;")
            conn.execute("BEGIN IMMEDIATE;")
            for task in batch:
                for op in task.operations:
                    conn.execute(op.query, op.params)
            conn.execute("COMMIT;")
            if full_sync:
                conn.execute("PRAGMA synchronous = NORMAL;")
            for task in batch:
                if not task.future.cancelled():
                    task.loop.call_soon_threadsafe(task.future.set_result, None)
        except Exception as exc:
            try:
                conn.execute("ROLLBACK;")
            except sqlite3.Error:
                pass
            if full_sync:
                conn.execute("PRAGMA synchronous = NORMAL;")
            for task in batch:
                if not task.future.cancelled():
                    task.loop.call_soon_threadsafe(task.future.set_exception, exc)

    async def execute_write(self, operations: Sequence[SqlWriteOperation], durable_full_sync: bool = False) -> None:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[None] = loop.create_future()
        self._queue.put(_WriteBatchTask(tuple(operations), future, loop, durable_full_sync))
        await future

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        self._queue.put(None)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

3. Встроенный PtyManager (без os.fork()) и адаптер OpenCode Go
Python

# src/aconsole/infrastructure/agents/opencode_go_adapter.py
from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class OpenCodeLaunchSpec:
    serve_argv: list[str]
    attach_argv: list[str]
    env: dict[str, str]
    sse_url: str


class OpenCodeGoAdapter:
    """Основной параллельный L2-двигатель (подписка OpenCode Go: DeepSeek-V4.1-Flash)."""

    DEFAULT_GO_MODEL: str = "opencode-go/deepseek-v4.1-flash"

    @classmethod
    def build_launch_spec(
        cls,
        tab_id: str,
        tab_token: str,
        mcp_port: int,
        opencode_port: int,
        session_id: str | None = None,
        model: str | None = None,
    ) -> OpenCodeLaunchSpec:
        password = secrets.token_urlsafe(24)
        cfg = {
            "model": model or cls.DEFAULT_GO_MODEL,
            "mcp": {
                "aconsole": {
                    "type": "remote",
                    "url": f"http://127.0.0.1:{mcp_port}/mcp",
                    "headers": {"Authorization": f"Bearer {tab_token}", "X-AConsole-Tab": tab_id},
                }
            },
        }
        env = {
            "OPENCODE_CONFIG_CONTENT": json.dumps(cfg, separators=(",", ":")),
            "OPENCODE_SERVER_PASSWORD": password,
            "ACONSOLE_TAB_TOKEN": tab_token,
            "ACONSOLE_TAB": tab_id,
        }
        base_url = f"http://127.0.0.1:{opencode_port}"
        attach = ["opencode", "attach", base_url] + (["-s", session_id] if session_id else [])
        return OpenCodeLaunchSpec(
            serve_argv=["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(opencode_port)],
            attach_argv=attach,
            env=env,
            sse_url=f"{base_url}/event",
        )

4. HumanPacer и BwrapConfinementRunner + Гейт запрета JS (tools/check_no_js.py)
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
    short_min_s: float = 3.5
    short_max_s: float = 8.5
    heavy_min_s: float = 9.0
    heavy_max_s: float = 22.0
    heavy_chars: int = 6000
    max_chatgpt_chars: int = 140000
    rotate_min_turns: int = 4
    rotate_max_turns: int = 6
    quiet_start_h: int | None = None
    quiet_end_h: int | None = None
    scale_factor: float = 1.0


class HumanPacer:
    """Лог-нормальные человекоподобные интервалы, ротация тредов и диета <= 40K токенов."""

    def __init__(self, cfg: PacerConfig | None = None) -> None:
        self._cfg = cfg or PacerConfig()

    def cooldown_s(self, response_chars: int) -> float:
        if self._cfg.scale_factor <= 0.0:
            return 0.0
        heavy = response_chars >= self._cfg.heavy_chars
        low = self._cfg.heavy_min_s if heavy else self._cfg.short_min_s
        high = self._cfg.heavy_max_s if heavy else self._cfg.short_max_s
        val = random.lognormvariate(math.log((low + high) * 0.42), 0.28)
        return round(max(low, min(high, val)) * self._cfg.scale_factor, 3)

    async def sleep_after(self, response_chars: int) -> float:
        sec = self.cooldown_s(response_chars)
        if sec > 0.0:
            await asyncio.sleep(sec)
        return sec

    def should_rotate(self, turns: int) -> bool:
        if turns < self._cfg.rotate_min_turns:
            return False
        return turns >= self._cfg.rotate_max_turns or random.random() < 0.45

    def enforce_diet(self, provider: str, prompt: str) -> str:
        if provider == "chatgpt" and len(prompt) > self._cfg.max_chatgpt_chars:
            return prompt[: self._cfg.max_chatgpt_chars] + "\n\n[TRUNCATED_BY_OBSCURA_DIET]"
        return prompt

    def is_quiet_hours(self) -> bool:
        if self._cfg.quiet_start_h is None or self._cfg.quiet_end_h is None:
            return False
        h = datetime.datetime.now().hour
        s, e = self._cfg.quiet_start_h, self._cfg.quiet_end_h
        return (s <= h < e) if s <= e else (h >= s or h < e)

Python

# tools/check_no_js.py
from __future__ import annotations

import sys
from pathlib import Path

FORBIDDEN_EXTS: frozenset[str] = frozenset({".js", ".jsx", ".mjs", ".cjs", ".tsx"})
IGNORED_DIRS: frozenset[str] = frozenset({".git", "node_modules", "dist", ".venv", "__pycache__"})


def main() -> int:
    bad = [
        p for p in Path.cwd().rglob("*")
        if p.is_file()
        and p.suffix.lower() in FORBIDDEN_EXTS
        and not any(part in IGNORED_DIRS for part in p.parts)
    ]
    if bad:
        sys.stderr.write("ERROR: Forbidden JS/JSX/TSX files detected (Strict .ts only):\n")
        for p in sorted(bad):
            sys.stderr.write(f"  - {p}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

5. Локальный CI-манифест (.aconsole/ci.toml)
Ini, TOML

[ci]
version = 1
fail_fast = false

[[ci.stages]]
name = "no_js_policy"
stack = "python"
argv = ["python3.15t", "tools/check_no_js.py"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "lint"
stack = "python"
argv = ["ruff", "check", "--output-format=json", "src", "tests"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "types"
stack = "python"
argv = ["basedpyright", "--outputjson", "src"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "arch"
stack = "python"
argv = ["lint-imports", "--config", ".importlinter.ini"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "security"
stack = "python"
argv = ["bandit", "-r", "src", "-f", "json", "-q"]
sandbox = "bwrap_ro"

[[ci.stages]]
name = "tests_and_leaks"
stack = "python"
argv = ["pytest", "-q", "--cov=aconsole", "--cov-fail-under=90"]
sandbox = "verifier_oid"

[[ci.stages]]
name = "ui_ts_strict"
stack = "typescript"
argv = ["npm", "--prefix", "ui", "run", "typecheck"]
sandbox = "verifier_oid"

[[ci.stages]]
name = "obscura_ts_strict"
stack = "typescript"
argv = ["npm", "--prefix", "obscura-ext", "run", "typecheck"]
sandbox = "verifier_oid"

6. Фронтенд на чистом Vite + TypeScript (ui/, 0 % JS/JSX)
JSON

// ui/tsconfig.json
{
  "compilerOptions": {
    "target": "ES2023",
    "module": "ESNext",
    "moduleResolution": "Bundler",
    "lib": ["ES2023", "DOM", "DOM.Iterable"],
    "strict": true,
    "allowJs": false,
    "checkJs": false,
    "noImplicitAny": true,
    "strictNullChecks": true,
    "noUncheckedIndexedAccess": true,
    "exactOptionalPropertyTypes": true,
    "noImplicitReturns": true,
    "noFallthroughCasesInSwitch": true,
    "isolatedModules": true,
    "verbatimModuleSyntax": true,
    "noEmit": true
  },
  "include": ["src/**/*.ts", "vite.config.ts"]
}

TypeScript

// ui/src/contracts/screens.ts
export type AgentKind = "claude" | "codex" | "opencode" | "cursor";
export type SessionMode = "dialog" | "concept" | "plan" | "execute" | "debug";
export type RightScreenKind = "session" | "plan" | "diff" | "concepts" | "tokens" | "index" | "settings";
export type SessionViewMode = "stream" | "pty";

export interface ServerEventEnvelope {
  readonly type: "event";
  readonly seq: number;
  readonly at: number;
  readonly event: Readonly<Record<string, unknown>>;
}

export interface ProjectDrafts {
  readonly composerText: string;
  readonly pendingPngPaths: readonly string[];
  readonly selectedPlanNodeId: string | null;
}

export interface PendingApprovalCard {
  readonly approvalId: string;
  readonly nonce: string;
  readonly toolName: string;
  readonly commandSummary: string;
  readonly riskTags: readonly string[];
  readonly expiresAtEpochMs: number;
}

TypeScript

// ui/src/transport/wsClient.ts
import type { ServerEventEnvelope } from "../contracts/screens";

export const PTY_FRAME_OUTPUT = 0x01;
export const PTY_FRAME_INPUT = 0x02;
const RESYNC_REQUIRED_CODE = -32005;

export class RpcError extends Error {
  constructor(public readonly code: number, message: string) {
    super(message);
  }
}

export class AconsoleWsClient {
  private ws: WebSocket | null = null;
  private reqSeq = 0;
  private lastEventSeq = 0;
  private readonly pending = new Map<string, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();
  private readonly ptyListeners = new Map<string, (data: Uint8Array) => void>();

  constructor(
    private readonly url: string,
    private readonly onEvent: (ev: ServerEventEnvelope) => void,
    private readonly onResync: () => Promise<void>,
  ) {}

  public connect(): void {
    const socket = new WebSocket(this.url);
    socket.binaryType = "arraybuffer";
    this.ws = socket;

    socket.onopen = (): void => {
      void this.syncAfterConnect();
    };
    socket.onmessage = (msg: MessageEvent): void => {
      if (msg.data instanceof ArrayBuffer) {
        this.handleBinary(new Uint8Array(msg.data));
      } else if (typeof msg.data === "string") {
        this.handleText(msg.data);
      }
    };
    socket.onclose = (): void => {
      for (const p of this.pending.values()) p.reject(new Error("WS disconnected"));
      this.pending.clear();
      window.setTimeout(() => this.connect(), 1500);
    };
  }

  public setSyncedSeq(seq: number): void {
    this.lastEventSeq = seq;
  }

  public subscribePty(tabUuid: string, cb: (chunk: Uint8Array) => void): () => void {
    this.ptyListeners.set(tabUuid, cb);
    return (): void => {
      this.ptyListeners.delete(tabUuid);
    };
  }

  public sendPtyInput(tabUuid: string, bytes: Uint8Array): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    const frame = new Uint8Array(1 + 16 + bytes.byteLength);
    frame[0] = PTY_FRAME_INPUT;
    frame.set(uuidToBytes(tabUuid), 1);
    frame.set(bytes, 17);
    this.ws.send(frame.buffer);
  }

  public call<T>(method: string, params: Readonly<Record<string, unknown>> = {}): Promise<T> {
    return new Promise<T>((resolve, reject) => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        reject(new Error("WS not open"));
        return;
      }
      const id = `req_${++this.reqSeq}`;
      this.pending.set(id, { resolve: (v) => resolve(v as T), reject });
      this.ws.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
    });
  }

  private async syncAfterConnect(): Promise<void> {
    if (this.lastEventSeq === 0) {
      await this.onResync();
      return;
    }
    try {
      const res = await this.call<{ events: readonly ServerEventEnvelope[] }>("events.catchup", {
        since_seq: this.lastEventSeq,
      });
      for (const ev of res.events) {
        this.lastEventSeq = ev.seq;
        this.onEvent(ev);
      }
    } catch (err: unknown) {
      if (err instanceof RpcError && err.code === RESYNC_REQUIRED_CODE) {
        await this.onResync();
      }
    }
  }

  private handleText(raw: string): void {
    const parsed = JSON.parse(raw) as Record<string, unknown>;
    if (parsed["type"] === "event" && typeof parsed["seq"] === "number") {
      if (parsed["seq"] === this.lastEventSeq + 1) {
        this.lastEventSeq = parsed["seq"];
        this.onEvent(parsed as unknown as ServerEventEnvelope);
      } else if (parsed["seq"] > this.lastEventSeq + 1) {
        void this.syncAfterConnect();
      }
      return;
    }
    const id = typeof parsed["id"] === "string" ? parsed["id"] : null;
    if (!id) return;
    const entry = this.pending.get(id);
    if (!entry) return;
    this.pending.delete(id);
    const err = parsed["error"] as { code?: number; message?: string } | undefined;
    if (err) entry.reject(new RpcError(err.code ?? -32603, err.message ?? "RPC error"));
    else entry.resolve(parsed["result"]);
  }

  private handleBinary(frame: Uint8Array): void {
    if (frame.byteLength < 17 || frame[0] !== PTY_FRAME_OUTPUT) return;
    const cb = this.ptyListeners.get(bytesToUuid(frame.subarray(1, 17)));
    if (cb) cb(frame.subarray(17));
  }
}

function uuidToBytes(uuid: string): Uint8Array {
  const hex = uuid.replace(/-/g, "");
  const out = new Uint8Array(16);
  for (let i = 0; i < 16; i++) out[i] = Number.parseInt(hex.slice(i * 2, i * 2 + 2), 16);
  return out;
}

function bytesToUuid(bytes: Uint8Array): string {
  const h = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

7. Расширение obscura-ext (чистый Vite + TypeScript, pageDriver.ts)
TypeScript

// obscura-ext/src/pageDriver.ts (MAIN world: HumanInputSimulator + FetchInterceptor)
import type { CitationItem, ObscuraProvider, PromptExecuteParams } from "./contracts";

const sleep = (ms: number): Promise<void> => new Promise((r) => window.setTimeout(r, ms));
const rand = (min: number, max: number): number => min + Math.random() * (max - min);

let activeStreamId: string | null = null;
let silentAudioCtx: AudioContext | null = null;

function emit(method: string, params: Record<string, unknown>): void {
  window.postMessage({ source: "OBSCURA_MAIN", method, params }, window.location.origin);
}

function toggleAntiThrottleAudio(enable: boolean): void {
  if (!enable) {
    if (silentAudioCtx) {
      void silentAudioCtx.close().catch(() => undefined);
      silentAudioCtx = null;
    }
    return;
  }
  if (silentAudioCtx) return;
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    gain.gain.value = 0.0001;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    silentAudioCtx = ctx;
  } catch {
    // Требуется первый пользовательский жест в сессии
  }
}

function parseDelta(
  obj: Readonly<Record<string, unknown>>,
  isPerplexity: boolean,
): { readonly delta: string; readonly citations: readonly CitationItem[] } {
  if (isPerplexity && typeof obj["text"] === "string") {
    const inner = JSON.parse(obj["text"]) as Record<string, unknown>;
    const rawWeb = Array.isArray(inner["web_results"]) ? inner["web_results"] : [];
    const citations: CitationItem[] = rawWeb
      .filter((w): w is Record<string, unknown> => typeof w === "object" && w !== null)
      .map((w) => ({
        title: typeof w["name"] === "string" ? w["name"] : "",
        url: typeof w["url"] === "string" ? w["url"] : "",
      }));
    const delta = typeof inner["answer_delta"] === "string"
      ? inner["answer_delta"]
      : (typeof inner["answer"] === "string" ? inner["answer"] : "");
    return { delta, citations };
  }
  const parts = (obj["message"] as Record<string, unknown> | undefined)?.["content"] as Record<string, unknown> | undefined;
  const list = parts?.["parts"];
  return { delta: Array.isArray(list) && typeof list[0] === "string" ? list[0] : "", citations: [] };
}

async function pumpSse(response: Response, streamId: string, isPerplexity: boolean): Promise<void> {
  if (!response.body) return;
  const reader = response.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  let seq = 0;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop() ?? "";
    for (const raw of lines) {
      const line = raw.trim();
      if (!line.startsWith("data:")) continue;
      const body = line.slice(5).trim();
      if (body === "[DONE]") continue;
      try {
        const { delta, citations } = parseDelta(JSON.parse(body) as Record<string, unknown>, isPerplexity);
        if (delta.length > 0 || citations.length > 0) {
          emit("stream.chunk", { stream_id: streamId, seq: ++seq, delta, citations });
          if (seq % 18 === 0) window.scrollBy({ top: rand(120, 260), behavior: "smooth" });
        }
      } catch {
        // Keep-alive фреймы
      }
    }
  }
  emit("stream.done", { stream_id: streamId, finish_reason: "stop" });
}

const nativeFetch = window.fetch.bind(window);
window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
  const res = await nativeFetch(input, init);
  const url = typeof input === "string" ? input : (input instanceof URL ? input.href : input.url);
  const target =
    url.includes("/backend-api/f/conversation") ||
    url.includes("/backend-api/conversation") ||
    url.includes("/rest/sse/perplexity_ask");
  if (!target || activeStreamId === null) return res;

  const sid = activeStreamId;
  if (res.status === 403) {
    emit("stream.error", { stream_id: sid, code: -32002, message: "Cloudflare/Arkose challenge (403)" });
    return res;
  }
  if (res.status === 429) {
    emit("stream.error", { stream_id: sid, code: -32001, message: "Provider rate limit (429)" });
    return res;
  }
  void pumpSse(res.clone(), sid, url.includes("perplexity")).finally(() => {
    if (activeStreamId === sid) activeStreamId = null;
    toggleAntiThrottleAudio(false);
  });
  return res;
};

async function humanClick(el: HTMLElement): Promise<void> {
  const rect = el.getBoundingClientRect();
  const cx = rect.left + rect.width * rand(0.25, 0.75);
  const cy = rect.top + rect.height * rand(0.25, 0.75);
  for (const t of ["pointerover", "pointermove", "mousedown", "mouseup", "click"] as const) {
    el.dispatchEvent(new MouseEvent(t, { bubbles: true, cancelable: true, clientX: cx, clientY: cy }));
    await sleep(rand(28, 95));
  }
}

async function humanSubmit(prompt: string, provider: ObscuraProvider): Promise<void> {
  const input = document.querySelector<HTMLElement>("#prompt-textarea, textarea[placeholder], [contenteditable='true']");
  if (!input) throw { code: -32004, message: `Input selector missing for ${provider}` };
  await humanClick(input);
  input.focus();
  await sleep(rand(350, 920));

  if (prompt.length > 80) {
    const dt = new DataTransfer();
    dt.setData("text/plain", prompt);
    const pasteEv = new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true });
    if (input.dispatchEvent(pasteEv)) document.execCommand("insertText", false, prompt);
    input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertFromPaste", data: prompt }));
  } else {
    for (let i = 0; i < prompt.length; i += Math.floor(rand(1, 3))) {
      document.execCommand("insertText", false, prompt.slice(i, i + 2));
      await sleep(rand(35, 110));
    }
  }

  await sleep(rand(450, 1250));
  const btn = document.querySelector<HTMLButtonElement>(
    "button[data-testid='send-button'], button[aria-label*='Submit'], button[aria-label*='Send']",
  );
  if (!btn || btn.disabled) throw { code: -32004, message: `Send button unavailable for ${provider}` };
  await humanClick(btn);
}

window.addEventListener("message", async (ev: MessageEvent): Promise<void> => {
  if (ev.source !== window || typeof ev.data !== "object" || ev.data === null) return;
  const msg = ev.data as { source?: string; id?: string; method?: string; params?: PromptExecuteParams };
  if (msg.source !== "OBSCURA_ISOLATED" || !msg.id || msg.method !== "prompt.execute" || !msg.params) return;

  try {
    activeStreamId = msg.params.stream_id;
    toggleAntiThrottleAudio(true);
    await humanSubmit(msg.params.prompt, msg.params.provider);
    window.postMessage(
      { source: "OBSCURA_MAIN_ACK", id: msg.id, result: { accepted: true, stream_id: msg.params.stream_id } },
      window.location.origin,
    );
  } catch (err: unknown) {
    activeStreamId = null;
    toggleAntiThrottleAudio(false);
    window.postMessage({ source: "OBSCURA_MAIN_ACK", id: msg.id, error: err }, window.location.origin);
  }
});

ЧАСТЬ V. КОНТРОЛЬНАЯ МАТРИЦА ГОТОВНОСТИ (GATE 0 – GATE 10)
Ворота	Критерий приёмки
Gate 0	

4 корзины сегрегации, реестр AIP-193, docs/00_INDEX.md, удалён VSIX-мост и 30 мёртвых RPC
Gate 0 Checklist.md
Gate 1 + 6	

5 чистых автоматов в domain/entities/, 0 внешних импортов, TD-HDG-RECOVERY-1, TD-HDG-RECEIPT-1, validate_contract() в freeze(), эшелоны E0–E3
Gate 6 Criteria.mdЕщё 1
Gate 2	

Единый STRICT DDL 3 БД (settings.db SQLCipher, state.db WAL, cache.db tmpfs), SqliteWriterThread на queue.Queue, ProjectDbRegistry (выгрузка 5 мин + ленивый Alembic), TokenTelemetryService, QuotaPolicy
Gate 2 Checklist.md
Gate 3 + 9	

Единый WebSocketGateway (EventRing(4096) + бинарный PTY 16 мс / 32 КиБ), PtyManager (start_new_session=True), OpenCodeGoAdapter (DeepSeek-V4.1-Flash + SSE), HookIngestRouter (540 с + Allow/Deny), 5-режимный Lean MCP
Gate 9 Criteria.mdЕщё 1
Gate 4	

FailClosedInspector (TD-SEC-7), TrustedGitRunner (TD-SEC-11/13), Shadow Git + Btrfs reflink, IndependentGateVerifier (TD-GATE-1), 2-фазные HMAC-токены
Gate 4 Checklist.md
Gate 5	

Obscura v2: SecretRedactor (+ .env), HumanPacer, CrossProviderDeltaSync (CTE), search_cache + FTS5, AsyncJob Deep Research, review_diff (ChatGPT Instant) + CircuitBreaker → OpenCode Go, MV3 расширение строго на .ts
Gate 5 Checklist.mdЕщё 1
Gate 7	

AstCompressor (LOD + interface_hash/body_hash), TokenBudgetPacker (1600 Б / 24 КиБ / 256 КиБ), PromptCacheStabilizer (аренда строго в хвосте, 90%+ KV-кэш)
Gate 7 Criteria.md
Gate 8	PolyglotQualityEngine (Волна 1 Python/TS/CSS+HTML), ActionableFinding, GranularityProvider, BwrapConfinementRunner, .aconsole/ci.toml, Tachyon (python3.15t) + tracemalloc, 4-языковой CodeGraph, ObsidianCanvasExporter (JSON Canvas 1.0 + blake2b)
Gate 10	Веб-оболочка Vite + Pure TypeScript (0 % JS/JSX/TSX) + xterm.js + Liquid Glass + CSD из gsettings, ApprovalOverlayView, все 6 экранов и 4 модала, tools/check_no_js.py и тест контраста WCAG AA зелёные
