# Индекс приложения

Карта каталога `aconsole_prototype`. Зачем он так устроен — в [DESCRIPTION.md](DESCRIPTION.md). Карта всего репозитория — в [../.project/INDEX.md](../.project/INDEX.md). Как агенту работать с проектом — в [../.project/PROJECT.md](../.project/PROJECT.md): активация `.venv`, команды проверки и правила правок.

## Корень каталога

| Путь | Назначение |
|---|---|
| `pyproject.toml` | Сборка пакета `aconsole`, зависимости и настройки проверок |
| `DESCRIPTION.md` | Полное описание этого каталога, включая роль `INDEX.md` |
| `INDEX.md` | Этот файл: где какой слой и какой документ его задаёт |
| `main.py` | Запуск демона через `bootstrap.daemon.main` |
| `src/` | Исходники демона и клиента. Импорт — имя папки слоя |
| `tests/` | Модульные и приёмочные тесты |
| `scripts/` | Сборка, генерация и проверки CI |
| `pack/` | Собранный wheel и статика клиента |

## src — слои MVP

| Путь | Содержание | Документ |
|---|---|---|
| `src/core/errors/` | AconsoleError, ErrorCategory, ErrorCode | ARCH-01, `.project/docs/00_INDEX.md`, FGate 1+6 |
| `src/core/tools/` | IdGenerator, PathSanitizer, JsonSerializer, JsonTextParser | ARCH-01. Это ядро, не скрипты CI |
| `src/domain/enums/domain_enums.py` | Общий словарь статусов и ролей | FGate 1+6, раздел 2 |
| `src/domain/entities/` | WorkSession, PlanTopology, PlanNode, NodeAttempt, ApprovalRecord, StateBlock, FreezeContractItem, SessionApprovalRule | ARCH-02 |
| `src/domain/graph/` | Tarjan, Kahn, критический путь, пересечение путей | ARCH-04 |
| `src/domain/policies/` | ScopePolicy, GateProfileValidator, QuotaPolicy | FGate 1+6, Gate 2 |
| `src/domain/quality/` | ActionableFinding, сжатие находок, отчёт CI-профиля для B04, T12 и W14 | QUA-01, FGate 8, I18 |
| `src/application/interfaces/inbound/` | ICommandHandler, IQueryHandler, IExecutionOrchestrator | FGate 1+6 |
| `src/application/interfaces/outbound/` | ILogger, IUnitOfWork, IGitRunner, ICheckProvider, ICiProfileRunner, IResearchBridge | FGate 1+6, I18 |
| `src/application/use_cases/` | Сценарии. I18 запускает проверенный CI-профиль | FGate 1+6, I18 |
| `src/infrastructure/persistence/` | Хранилище: settings, state, миграции. Файлы баз — `../data/` | ARCH-03, Gate 2, Note DB Architecture |
| `src/contracts/` | DTO и каталоги RPC/MCP на msgspec | CTR-01…CTR-05, FGate 3+9 |
| `src/bootstrap/` | daemon, контейнер, проводка ядра, эшелоны E0–E3 | ARCH-05 |
| `src/presentation/interfaces/mvp_protocol.py` | IViewChannel, IPresenter, IMcpTool, IEventRing | Note UI, FGate 1+6 |
| `src/presentation/client/` | Vite + strict TypeScript | Note UI, Gate 10 |
| `src/presentation/client/src/contracts/` | Сгенерированные типы экранов и RPC | CTR-01, `scripts/gen_ts_contracts.py` |
| `src/presentation/client/src/transport/` | WebSocket-клиент | CTR-01, Gate 10 |
| `src/presentation/client/src/store/` | Состояние сессии | Note UI |
| `src/presentation/client/src/presenters/` | Presenter боковой панели | Note UI |
| `src/presentation/client/src/views/` | Passive DOM и терминал xterm.js | Gate 10 |

Сборка клиента пишет результат в `pack/presentation/` (`vite.config.ts`, `outDir`).

## tests

| Путь | Что проверяет |
|---|---|
| `tests/unit/core/` | Ошибки, идентификаторы, пути, JSON, гранулярность, запрет сырого SQL |
| `tests/unit/domain/` | Пять автоматов, граф, политики, находки качества |
| `tests/unit/contracts/` | Живой каталог RPC, размер Lean MCP, снимок, идемпотентность генератора TS |
| `tests/unit/bootstrap/` | Импорт E0 без базы проекта и без CLI-адаптеров |
| `tests/acceptance/g0/` … `tests/acceptance/g10/` | Приёмочные тесты по воротам. Конкретный файл задаёт карточка вершины |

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
| `scripts/build.sh` | Wheel в `pack/` и `vite build` в `pack/presentation/` |
| `scripts/clear_cache.py` | Снятие кэша инструментов вручную |

Порядок `ci.sh`: asyncio-preflight, GIL, ruff, basedpyright, import-linter, granularity, no-raw-sql, no-js, tsc, pytest, клиентские тесты и e2e, сборка, релизные ворота G0–G10. Нулевой код закрывает Gate 0 и Gate 1+6.

## pack

| Путь | Что появляется после `scripts/build.sh` |
|---|---|
| `pack/*.whl` | Пакет `aconsole` |
| `pack/presentation/` | Статика клиента |
| `pack/.gitkeep` | Единственный файл каталога, который хранится в git |
