# Индекс приложения

Карта каталога `aconsole_prototype`. Зачем он так устроен — в [DESCRIPTION.md](DESCRIPTION.md). Карта всего репозитория — в [../.project/INDEX.md](../.project/INDEX.md). Как агенту работать с проектом — в [../.project/PROJECT.md](../.project/PROJECT.md): активация `.venv`, команды проверки и правила правок.

## Корень каталога

| Путь | Назначение |
|---|---|
| `pyproject.toml` | Сборка пакета `aconsole`, зависимости, настройки проверок и подключение хука `hatch_build.py` |
| `DESCRIPTION.md` | Полное описание этого каталога, включая роль `INDEX.md` |
| `INDEX.md` | Этот файл: где какой слой и какой документ его задаёт |
| `main.py` | Запуск демона через `bootstrap.daemon.main` |
| `hatch_build.py` | Хук wheel: вкладывает `bundle.json` и стартовые пакеты в `bootstrap/starter_extensions` |
| `src/` | Исходники демона и клиента. Импорт — имя папки слоя |
| `extensions/` | Исходники пяти стартовых пакетов: Ruff, Pyright, Vulture, Python Profiler, pre-commit |
| `tests/` | Модульные и приёмочные тесты |
| `scripts/` | Сборка, генерация, каталог расширений и проверки CI |
| `pack/` | Собранный wheel, статика клиента и ZIP-пакеты расширений |

## src — слои MVP

| Путь | Содержание | Документ |
|---|---|---|
| `src/core/errors/` | AconsoleError, ErrorCategory, ErrorCode | ARCH-01, `.project/docs/00_INDEX.md`, FGate 1+6 |
| `src/core/tools/` | IdGenerator, PathSanitizer, JsonSerializer, JsonTextParser | ARCH-01. Это ядро, не скрипты CI |
| `src/domain/enums/domain_enums.py` | Общий словарь статусов и ролей | FGate 1+6, раздел 2 |
| `src/domain/entities/` | WorkSession, PlanTopology, PlanNode, NodeAttempt, ApprovalRecord, StateBlock, FreezeContractItem, SessionApprovalRule | ARCH-02 |
| `src/domain/graph/` | Tarjan, Kahn, критический путь, пересечение путей | ARCH-04 |
| `src/domain/analysis/` | Типы живого состояния, ключи целей проверок, сравнение находок с точкой сессии | CHANGELOG 0.2.14, `../.project/docs/10_PROJECT_STATE.md` |
| `src/domain/policies/` | ApprovalPolicy (режимы, риски, правила), ScopePolicy, GateProfileValidator, QuotaPolicy, PaceVerdict | FGate 1+6, Gate 2, CHANGELOG 0.2.6 и 0.2.10 |
| `src/domain/quality/` | ActionableFinding, сжатие находок, отчёт CI-профиля для B04, T12 и W14 | QUA-01, FGate 8, I18 |
| `src/application/interfaces/inbound/` | ICommandHandler, IQueryHandler, IExecutionOrchestrator | FGate 1+6 |
| `src/application/interfaces/outbound/` | ILogger, IUnitOfWork, IGitRunner, ICheckProvider, ICiProfileRunner, IResearchBridge, порты расширений и состояния проекта | FGate 1+6, I18, CHANGELOG 0.2.14 |
| `src/application/use_cases/` | Сценарии. I18 запускает проверенный CI-профиль; `manage_extensions`, `read_project_state` и сводка состояния — CHANGELOG 0.2.14 | FGate 1+6, I18 |
| `src/application/context/` | AST-сжатие, бюджеты токенов, стабилизация prompt cache, редакция секретов | Gate 7, FGate 1+6 |
| `src/infrastructure/persistence/` | Хранилище: settings, state, миграции. Профиль сессии — в `work_sessions.profile_id` (ревизия 0011), инвентарь и отчёты анализа — в ревизии 0013, импорты индекса — в 0014. Файлы баз — `../data/` | ARCH-03, Gate 2, Note DB Architecture |
| `src/infrastructure/web/` | Каталог сайтов, переносимые скиллы и запуск браузера с отдельным профилем | `../.project/docs/12_WEB_ACCOUNTS.md` |
| `src/infrastructure/extensions/` | Встроенный каталог из `bundle.json`, внешний TUF, пакеты, манифест, снимок входов и запуск в Bubblewrap | CHANGELOG 0.2.14 и 0.2.15, `../.project/docs/10_PROJECT_STATE.md` |
| `src/infrastructure/agents/` | Адаптеры Claude Code, Codex, OpenCode, Cursor; хуки разрешений, квоты и журналы расхода | FGate 3+9, CHANGELOG 0.2.6 и 0.2.10 |
| `src/infrastructure/pty/` | PTY-сессии, нормализатор потока, ring buffer | FGate 3+9, Gate 9 |
| `src/infrastructure/git/` | Доверенный Git, чекпоинты, scoped diff, интеграция сессий | Gate 4 |
| `src/infrastructure/index/` | Живой инвентарь, инкрементальный индекс и парсеры Python, Rust, TypeScript, C#, документов и конфигурации | Gate 7, CHANGELOG 0.2.13 и 0.2.14 |
| `src/infrastructure/quality/` | CI-профили, разбор диагностики и ActionableFinding | Gate 8 |
| `src/infrastructure/research/` | API- и ручной провайдеры исследования, редакция секретов | Gate 5 |
| `src/infrastructure/runtime/`, `security/`, `vault/` | Изоляция запуска, независимая проверка, Obsidian Canvas | Gate 4, Gate 8 |
| `src/infrastructure/attachments/`, `ast/` | Проверка PNG и AST-утилиты | Gate 10, Gate 7 |
| `src/contracts/` | DTO и каталоги RPC/MCP на msgspec, включая анализ, расширения и состояние проекта | CTR-01…CTR-05, FGate 3+9 |
| `src/bootstrap/` | daemon, контейнер, проводка ядра, эшелоны E0–E3, браузерные сервисы, службы расширений со встроенным каталогом, анализ проекта, доступ CLI, реестр открытых проектов (`browser_projects.py`), их закрытие и простой | ARCH-05, CHANGELOG 0.2.14–0.2.16 |
| `src/presentation/transport/` | WebSocket, RPC, PTY-мультиплексор и приём hook-событий | CTR-01, FGate 3+9, Gate 9 |
| `src/presentation/mcp/` | Lean MCP и фильтрация инструментов по режиму | FGate 8, Gate 8 |
| `src/presentation/interfaces/mvp_protocol.py` | IViewChannel, IPresenter, IMcpTool, IEventRing | Note UI, FGate 1+6 |
| `src/presentation/client/` | Vite + strict TypeScript | Note UI, Gate 10 |
| `src/presentation/client/src/contracts/` | Сгенерированные типы экранов и RPC | CTR-01, `scripts/gen_ts_contracts.py` |
| `src/presentation/client/src/transport/` | WebSocket-клиент и управляющее соединение `control_link` | CTR-01, Gate 10, CHANGELOG 0.2.16 |
| `src/presentation/client/src/store/` | Состояние сессии, очередь запросов разрешений, подписчик живого состояния проекта, список проектов и раскладка окна | Note UI, CHANGELOG 0.2.10, 0.2.14 и 0.2.16 |
| `src/presentation/client/src/presenters/` | Presenter боковой панели, рабочих панелей и создания сессии с защитой от повторного запроса | Note UI, CHANGELOG 0.2.11 |
| `src/presentation/client/src/views/` | Passive DOM: оболочка с карточкой проектов и «Рядом», проект, сессии, терминал xterm.js, панели рабочей зоны, approval panel, «Расширения», «Диагностика» и маячки сессии | Gate 10, CHANGELOG 0.2.14–0.2.16 |

Сборка клиента пишет результат в `pack/presentation/` (`vite.config.ts`, `outDir`). Встроенный каталог стартовых пакетов лежит в wheel (`bootstrap/starter_extensions`), для запуска из дерева `run.sh` указывает `ACONSOLE_BUNDLED_EXTENSIONS_DIR=pack/extensions`. Установленные пакеты расширений, кеш внешнего TUF-каталога и helper песочницы демон держит в `<каталог settings.db>/extensions/`, то есть в `../data/extensions/`; этот каталог не входит в git.

## tests

| Путь | Что проверяет |
|---|---|
| `tests/unit/core/` | Ошибки, идентификаторы, пути, JSON, гранулярность, запрет сырого SQL |
| `tests/unit/domain/` | Пять автоматов, граф, политики, находки качества |
| `tests/unit/contracts/` | Живой каталог RPC, размер Lean MCP, снимок, идемпотентность генератора TS |
| `tests/unit/bootstrap/` | Импорт E0, открытие, изоляция, простой и закрытие проектов, повтор `session.create`, доставка разрешений, `run.sh --restart`, наблюдение OpenCode, занятость терминала, анализ проекта, доступ CLI, установка всех пяти стартовых пакетов из `bundle.json` и проверка повреждённого bundle |
| `tests/unit/infrastructure/` | Конфигурация разрешений, чтение запросов, лимиты CLI, пути баз, журналы расхода, пакеты и запуск расширений |
| `tests/acceptance/g0/` … `tests/acceptance/g10/` | Приёмочные тесты по воротам. Конкретный файл задаёт карточка вершины |
| `src/presentation/client/tests/e2e/several_projects.e2e.ts` | Карточка проектов, «Рядом», лимит, предупреждение и закрытие на настоящем демоне |
| `src/presentation/client/tests/e2e/starter_extensions.e2e.ts` | Установка пяти пакетов из wheel без каталога и запуск проверок |

Перед запуском тестов активируй окружение из корня репозитория: `source .venv/bin/activate`, затем перейди в `aconsole_prototype/`. Из этого каталога то же самое — `source ../.venv/bin/activate`. Системный `python` может не содержать `pytest`; тогда используй `../.venv/bin/python -m pytest`. Подробнее — в [../.project/PROJECT.md](../.project/PROJECT.md).

## scripts

| Путь | Роль в CI |
|---|---|
| `scripts/ci.sh` | Полный прогон. Журнал в командах GitHub Actions: `::group::`, `::error::` |
| `scripts/check.sh` | `ci.sh` и обновление `.project/docs/iterations/ITER-F1.md` |
| `scripts/check_granularity.py` | 1 файл = 1 публичный класс, не длиннее 200 строк |
| `scripts/check_no_raw_sql.py` | Сырой SQL вне `persistence/` |
| `scripts/check_no_js.py` | Нет `.js` / `.jsx` / `.tsx` в `presentation/client/src` |
| `scripts/gen_ts_contracts.py` | `src/contracts` → `presentation/client/src/contracts` |
| `scripts/build.sh` | Стартовые пакеты, wheel в `pack/` и `vite build` в `pack/presentation/` |
| `scripts/build_metadata.py` | Общий build ID, `build.json` и `SHA256SUMS` для wheel и bundle |
| `scripts/build_extensions.py` | ZIP-пакеты пяти анализаторов, `bundle.json` и кеш загрузок в `pack/extensions/` |
| `scripts/extension_artifacts.py` | Закреплённые по хешу загрузки Ruff, Pyright, Vulture, pre-commit и Node |
| `scripts/extension_catalog.py` | Ключи, сборка и подпись внешнего TUF-каталога, продление метаданных |
| `scripts/probe_asyncio.py` | Preflight asyncio в `ci.sh` |
| `scripts/clear_cache.py` | Снятие кэша инструментов вручную |

Порядок `ci.sh`: asyncio-preflight, GIL, ruff, basedpyright, import-linter, granularity, no-raw-sql, no-js, tsc, pytest, клиентские тесты и e2e, сборка со стартовыми пакетами, проверка стартовых пакетов, e2e собранного кандидата (`project_state` и `starter_extensions`), релизные ворота G0–G10. Нулевой код закрывает Gate 0 и Gate 1+6.

## pack

| Путь | Что появляется после сборки |
|---|---|
| `pack/*.whl` | Пакет `aconsole` со встроенным каталогом `bootstrap/starter_extensions` |
| `pack/presentation/` | Статика клиента |
| `pack/extensions/` | ZIP-пакеты пяти анализаторов и `bundle.json` |
| `pack/extension-downloads/` | Кеш закреплённых загрузок для повторной сборки |
| `pack/.gitkeep` | Единственный файл каталога, который хранится в git |
