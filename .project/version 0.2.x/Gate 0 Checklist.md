Фаза 0. Архитектурный базис, аудит техдолга и контрактный фриз[Аудит 0.1.5+a] ──► [4 Корзины сегрегации] ──► [Вырезка мёртвого груза] ──► [Реестр AIP-193]
                                                                                   │
┌──────────────────────────────────────────────────────────────────────────────────┘
▼
[Ревизия индексации: CodeGraph + AST + Vault] ──► [Старт docs/00_INDEX.md] ──► [Gate 0]
1. Сегрегация кодовой базы 0.1.5+a (Четыре корзины)Для исключения дублирования работы и сохранения проверенных решений код прототипа 0.1.5+a разделяется на четыре изолированные категории [cite: 105, 112]:КорзинаМодули и компоненты из 0.1.5+aДействие в 0.2.01. Забираем как есть• Слои core, domain, application, infrastructure, contracts [cite: 11, 112]
• Контракты import-linter, строгий basedpyright all [cite: 11, 55, 112]
• Кодеки msgspec.Struct(frozen=True, kw_only=True) и генератор схем [cite: 11, 80, 112]
• Батч-писатель SQLite (однопоточный Writer с очередью транзакций) [cite: 11, 107, 112]
• Движок приватного индекса Git (GIT_INDEX_FILE $\rightarrow$ refs/aconsole/checkpoints/...) [cite: 11, 49, 112]
• Парсер gate_profile, расчёт contract_sha256 и scope_contains [cite: 112]
• Хэширование AST (interface_hash vs body_hash) и контекстный шейпер [cite: 112, 162]Переносим в чистый репозиторий с адаптацией к микромодульности («1 файл = 1 класс») [cite: 112, 136]. Удаляем зависимости от GTK/Adwaita [cite: 112].2. Точечно чиним• isolation_check (инспектор Podman) [cite: 109, 112]
• index_lint (Ruff) и изоляция bwrap [cite: 109, 112]
• GitRunner (вызовы plumbing Git) [cite: 109, 112]
• Адаптеры CLI (Claude, Codex, OpenCode, Cursor) [cite: 104, 112]
• Автоматы Plan, PlanTopology, PipelineState [cite: 106, 112]
• Таблицы концепций concept_documents, concept_revisions [cite: 108, 112, 114]
• Учёт токенов usage_log.py и token_ledger [cite: 108, 112]• Поднимаем isolation_check из предупреждения в жёсткий отказ запуска (TD-SEC-7) [cite: 106, 109, 112].
• index_lint: запуск только внутри bwrap (--ro-bind, --cap-drop ALL) [cite: 109, 112].
• GitRunner: изоляция через снимок конфигурации (TD-SEC-11) [cite: 106, 109, 112].
• Добавляем статусы accepted и superseded (TD-HDG-RECOVERY-1) [cite: 106, 112].
• Концепции: переводим первичный ключ на slug и связываем через concept_links [cite: 108, 112, 114].
• Персистентность токенов: сохраняем в таблицу token_usage_events [cite: 108, 112, 143].3. Заменяем оболочку• Второй рантайм Python 3.15 с GIL [cite: 11, 79, 112]
• UI-стек GTK 4.14 + Libadwaita 1.5 + VTE 0.76 [cite: 11, 112]
• Отдельный процесс aconsole-pty (sidecar) [cite: 11, 79, 112]
• Unix Domain сокет на 111 методов и 24 события [cite: 79, 102, 112]• Единый процесс демона aconsoled (Python 3.15) со встроенным PtyManager [cite: 106, 107, 112].
• Веб-интерфейс Vite + TypeScript + xterm.js поверх одного WebSocket (текстовые RPC-кадры + бинарный PTY) [cite: 106, 107, 112].4. Выбрасываем (мёртвый груз)• VSIX-мост Code OSS (xvfb-run, --disable-workspace-trust) [cite: 98, 102, 112]
• Порог RSS $\le 120$ МиБ в Tier 3 (TD-HDG-MEM-1) [cite: 49, 103, 112]
• Таблицы workspaces, leases, frecency, events [cite: 102, 108, 112]
• 30 неиспользуемых методов RPC и 6 мёртвых событий [cite: 102, 112]
• Заглушечный AgentKind.GROK и политика scenario [cite: 105, 112]
• Трёхстороннее слияние статусов через Obsidian Vault [cite: 96, 112]Полная ликвидация из кодовой базы, схем БД и контрактов [cite: 112].2. Ликвидация мёртвого груза и неиспользуемых интерфейсовВ 0.1.5+a накопился значительный объём невызываемого кода, который создавал иллюзию функциональности, расходуя память и контекст [cite: 101, 102, 104]:Вырезка 30 мёртвых RPC-методов: Из контракта удалены методы, не имеющие обработчиков во фронтенде: git/operation, plan/directionGate, approval/list, palette/resetRanking, knowledge/noteUri, setup/previewFix, setup/applyFix и др. [cite: 30, 31, 102]Ликвидация 6 необрабатываемых типов событий: Удалены из UiEvent: Toast, Banner, OperationProgress, VaultEditRejected, ScreenTextRequested (устранена угроза зависания при ожидании screenTextReply) и TabFocusRequested [cite: 32, 102].Устранение оверинжиниринга хранилища:Таблицы workspaces и leases удалены: владение каталогом перенесено напрямую в work_sessions, а аренда узла — в plan_nodes (lease_holder_tab, lease_expires_at) [cite: 102, 108, 143].Таблица frecency удалена: ранжирование палитры переведено на клиентский алгоритм без I/O в SQLite [cite: 20, 102, 108].Виртуальная таблица files_fts включена в официальные миграции Alembic (ранее создавалась динамически в обход DDL) [cite: 102, 108].Удаление VSIX-моста Code OSS: Полный отказ от запуска скрытого VS Code / Code OSS через xvfb-run с небезопасным флагом --disable-workspace-trust [cite: 98, 102, 112]. Все проверки переведены на детерминированные CLI-линтеры внутри песочницы bwrap [cite: 101, 109, 137].3. Формализация реестра ошибок по стандарту Google AIP-193Все ошибки системы стандартизированы в слое core/errors/ [cite: 131, 137]. Запрещены нетипизированные строковые исключения и общие коды [cite: 24, 129].Базовые типы (src/aconsole/core/errors/)# src/aconsole/core/errors/error_category.py
from enum import StrEnum

class ErrorCategory(StrEnum):
    DOMAIN = "domain"          # Нарушение бизнес-инвариантов и FSM
    VALIDATION = "validation"  # Некорректные параметры запроса или схемы
    SECURITY = "security"      # Нарушение изоляции, отказ доступа, риски
    INFRA = "infra"            # Сбои I/O, Git, SQLite, процессов, сети
# src/aconsole/core/errors/aconsole_error.py
from dataclasses import dataclass, field
from typing import Mapping, Any
from .error_category import ErrorCategory
from .error_code import ErrorCode

@dataclass(frozen=True, slots=True)
class AconsoleError(Exception):
    code: ErrorCode
    category: ErrorCategory
    message: str                      # Техническое сообщение на английском
    retryable: bool = False
    hint: str | None = None           # Руководство к действию для агента или пользователя
    details: Mapping[str, Any] = field(default_factory=dict)

    def __str__(self) -> str:
        base = f"[{self.category.upper()}:{self.code.value}] {self.message}"
        if self.hint:
            base += f" (Hint: {self.hint})"
        return base
Канонические диапазоны кодов (ErrorCode)$-32700 \dots -32000$ (Транспорт и сессия WebSocket): PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, SERVER_BUSY, RESYNC_REQUIRED [cite: 81, 215, 217].$1000 \dots 1999$ (Loopback HTTP Ingest & Hooks): INGEST_UNAUTHORIZED (1001), INGEST_TAB_MISMATCH (1002), INGEST_PAYLOAD_INVALID (1003), INGEST_ORIGIN_FORBIDDEN (1004) [cite: 215, 217].$2000 \dots 2999$ (Сессии, контейнеры, Worktree, Git):WORKTREE_BUSY (2001): Каталог захвачен другой сессией (вызов Handoff) [cite: 122].ISOLATION_VIOLATION (2002): Обнаружено монтирование хостового $HOME, .ssh, баз данных (TD-SEC-7) [cite: 122].GIT_COMMAND_FAILED (2003): Plumbing-команда Git завершилась с кодом ошибки [cite: 122].AGENT_SLOT_LIMIT (2004): Превышен лимит параллельных слотов данного CLI [cite: 122, 130].POLICY_UNSUPPORTED (2005): Агент не поддерживает выбранный режим (например, Cursor на Allow) [cite: 122, 130].$3000 \dots 3999$ (Барьер согласований и чекпоинты):APPROVAL_NOT_FOUND (3001), APPROVAL_EXPIRED (3002), CONFIRM_TOKEN_INVALID (3003) [cite: 217].$4000 \dots 4999$ (H-DAG, шаги и ворота):PLAN_FROZEN (4001), NODE_TRANSITION_INVALID (4002), ATTEMPTS_EXHAUSTED (4003), SCOPE_VIOLATION (4004), GATE_VERIFICATION_FAILED (4005) [cite: 217].$5000 \dots 5999$ (Индексация, граф кода, Obsidian, Perplexity):CODEGRAPH_PARSE_ERROR (5001), BLAST_RADIUS_TARGET_UNKNOWN (5002), AST_SKELETON_FAILED (5003), RESEARCH_TIMEOUT (5004), VAULT_SYNC_CONFLICT (5005) [cite: 217].4. Комплексная проверка и ревизия индексации проектаВ версиях 0.1.x подсистема индексации страдала от структурных противоречий [cite: 102]: данные графа кода перемешивались с заметками Obsidian в общих таблицах kb_nodes и kb_edges [cite: 102], прямое чтение файлов агентами сжигало 85–90% контекста [cite: 37, 43], а прямая визуализация всех AST-вершин в Obsidian превращала граф заметок в нечитаемый «волосяной шар» (hairball) [cite: 154].В AConsole 0.2.0 архитектура индексации полностью перестроена по двухуровневой схеме [cite: 154]:                       [ ИСХОДНЫЙ КОД РЕПОЗИТОРИЯ ]
                                    │
                  AST-парсинг (tree-sitter / ast)
                                    ▼
       ┌─────────────────────────────────────────────────────────┐
       │   УРОВЕНЬ 1: ТЕХНИЧЕСКИЙ ГРАФ КОДА В SQLITE (state.db)  │
       │   • code_files, code_symbols, code_edges (imports/calls)│
       │   • files_fts (FTS5 полнотекстовый поиск по коду)       │
       │   • Рекурсивный CTE Blast Radius (глубина 1..3 хопа)   │
       └────────────────────────────┬────────────────────────────┘
                                    │
              ┌─────────────────────┴─────────────────────┐
              ▼                                           ▼
┌───────────────────────────────┐           ┌───────────────────────────────┐
│     КОНТЕКСТ АГЕНТА (MCP)     │           │   УРОВЕНЬ 2: OBSIDIAN VAULT   │
│ • AST-скелеты (inspect_outline│           │ • Только архитектурные модули │
│ • Двойной хэш interface/body  │           │ • Задачи плана (DAG Nodes)    │
│ • Стабилизированный префикс   │           │ • Сгенерированный Canvas 1.0  │
│   (90%+ попадание в KV-кэш)   │           │ • Без тысяч мелких AST-нод!   │
└───────────────────────────────┘           └───────────────────────────────┘
Ключевые инварианты подсистемы индексации 0.2.0:Физическое разделение таблиц в state.db:Таблицы code_files, code_symbols, code_edges и виртуальная files_fts хранят только синтаксическую структуру проекта [cite: 108, 143].Таблицы kb_nodes, kb_edges и note_fts изолированы и хранят исключительно человеческие знания: архитектурные решения (ADR), проверенные факты и концепции [cite: 108, 143].Двойное хэширование AST (interface_hash vs body_hash):Для каждого файла вычисляются два дайджеста [cite: 162]:interface_hash: хэш сигнатур классов, методов, типов аргументов и возвращаемых значений без тел функций [cite: 162].body_hash: полный хэш файла [cite: 162].Эффект: если агент изменил реализацию внутри функции, body_hash меняется, но interface_hash остаётся прежним [cite: 162]. Внешний Blast Radius не активируется, тайпчекеры по зависимым модулям не перезапускаются, провайдерский Prompt Cache не инвалидируется [cite: 162].AST-скелетирование (ast_skeleton_cache в cache.db):При чтении зависимостей инструментом code_read / step_begin тела внешних функций заменяются на ... [cite: 37, 48, 144].Это сокращает потребление входных токенов на 85–90% за 0 мс (кэшируется в RAM/tmpfs) [cite: 37, 48, 144, 147].Детерминированный Blast Radius (Recursive CTE):Расчёт распространения изменений выполняется внутри SQLite рекурсивным запросом глубиной до 3 хопов [cite: 48, 49, 154]:WITH RECURSIVE blast_cte(symbol_id, depth) AS (
    SELECT code_edges.dst_symbol_id, 1
    FROM code_edges
    WHERE code_edges.src_symbol_id = :target_symbol AND code_edges.kind IN ('imports', 'calls', 'inherits')
    UNION ALL
    SELECT code_edges.dst_symbol_id, blast_cte.depth + 1
    FROM code_edges
    JOIN blast_cte ON code_edges.src_symbol_id = blast_cte.symbol_id
    WHERE blast_cte.depth < 3
)
SELECT symbol_id, MIN(depth) AS depth
FROM blast_cte
GROUP BY symbol_id
LIMIT 100;
Защита Obsidian Vault от замусоривания:В Obsidian экспортируются только высокоуровневые модули и задачи H-DAG (.canvas и .md) [cite: 5, 6, 154]. Технические вызовы функций и классы остаются внутри SQLite [cite: 154].5. Инициализация генерального индекса документации (docs/00_INDEX.md)В репозитории сформирован мастер-реестр документации:# Архитектурный реестр и индекс документации AConsole 0.2.0

## 1. Архитектурное ядро и моделирование
- [ARCH-01] Clean Architecture, микромодульность («1 файл = 1 класс») и C# MVP
- [ARCH-02] Спецификация 5 доменных конечных автоматов (WorkSession, PlanTopology, PlanNode, NodeAttempt, Approval)
- [ARCH-03] Трёхконтурное хранилище (settings.db SQLCipher, state.db SQLite WAL, cache.db tmpfs) и DDL
- [ARCH-04] Иерархический граф задач H-DAG (L0/L1/L2) и защита от разрастания
- [ARCH-05] Эшелоны ленивой загрузки (E0–E3) и политика жизненного цикла процессов

## 2. Протоколы и контракты
- [CTR-01] WebSocket-шлюз (текстовый JSON-RPC 2.0 + бинарный PTY)
- [CTR-02] 12-инструментальный сервер Lean MCP и матрица 5 режимов сессий
- [CTR-03] Loopback HTTP Ingest телеметрии и вебхуков агентов
- [CTR-04] Нормализатор ANSI-потока и Stream UI
- [CTR-05] Единый реестр ошибок AIP-193 (AconsoleError)

## 3. Безопасность и среды
- [SEC-01] Политики ExecutionTarget (AgentTarget, AnalysisTarget, VerifierTarget)
- [SEC-02] Доверенный Git-раннер и теневые чекпоинты (Shadow Git)
- [SEC-03] Барьер рисков, Confirm-токены и сессионный Allowlist v2
- [SEC-04] Автономная верификация ворот по OID вне рабочего дерева

## 4. Контур качества и индексация
- [QUA-01] Полиглотный движок статического анализа и модель ActionableFinding
- [QUA-02] Локальный CI-паритет (.aconsole/ci.toml)
- [KNB-01] Индексация кодовой базы, AST-скелетирование и расчёт Blast Radius
- [KNB-02] Интеграция с Perplexity Pro и реестр концепций (slug)
- [KNB-03] Двусторонняя синхронизация с Obsidian Vault (JSON Canvas 1.0)
- [KNB-04] Персистентный учёт токенов и стабилизация Prompt KV-Cache
Критерии приемки Фазы 0 (Gate 0 Checklist)[x] Сегрегация завершена: все модули 0.1.5+a распределены по 4 корзинам [cite: 105, 112].[x] Мёртвый груз удалён: 30 методов RPC, 6 событий, VSIX-мост и таблицы workspaces/leases/frecency исключены из спецификаций [cite: 102, 108, 112].[x] Реестр ошибок формализован: базовый тип AconsoleError с типизированными категориями и кодами AIP-193 зафиксирован в core/errors/ [cite: 137, 215, 216].[x] Индексация верифицирована: подтверждено разделение технического графа кода (state.db) и базы знаний (kb_nodes / Obsidian), внедрено двойное хэширование AST и локализован Blast Radius [cite: 108, 154, 162].[x] Мастер-индекс создан: документ docs/00_INDEX.md развёрнут [cite: 12].
