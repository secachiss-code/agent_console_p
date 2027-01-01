# Индекс репозитория AConsole

[Terra 6.1 · клиент 0.2.40](docs/20_DESIGN_TERRA/README.md) · [Реализация и приёмка](docs/20_DESIGN_TERRA/IMPLEMENTATION-REPORT.md)


Единая карта. Что означает этот каталог — в [DESCRIPTION.md](DESCRIPTION.md). Устройство приложения — в [../aconsole_prototype/INDEX.md](../aconsole_prototype/INDEX.md). Как агенту работать с проектом — в [PROJECT.md](PROJECT.md): окружение, команды, правила и критерий готовности.

## Реализация 0.2.x

[Архитектура, аудит, DAG-H и тест-дизайн](docs/00_INDEX.md) · [Живое состояние и расширения](docs/10_PROJECT_STATE.md) · [Несколько проектов](docs/11_MULTI_PROJECT.md) · [Веб-аккаунты](docs/12_WEB_ACCOUNTS.md) · [Дашборд](docs/plan/DASHBOARD.md) · [Предупреждения](docs/WARNING.md) · [История изменений](CHANGELOG.md).

## Как работать агенту

[PROJECT.md](PROJECT.md) — точка входа для AI-агента. Там описаны обязательная активация `.venv`, команды `pytest`, `ruff`, `basedpyright` и `ci.sh`, границы правок и формат отчёта. Прямой системный `python` может не содержать `pytest`; из `aconsole_prototype/` используй `source ../.venv/bin/activate` или `../.venv/bin/python`.

## Корень

| Путь | Роль |
|---|---|
| `.project/` | Контейнер работы: этот индекс, инструкция агенту `PROJECT.md`, полное описание, досье версий, реестр `docs/` |
| `aconsole_prototype/` | Приложение: исходники, тесты, скрипты, `pyproject.toml`, собранные пакеты |
| `data/` | Базы прототипа и установленные расширения. Состав — в разделах «Базы» и «Расширения» |
| `LICENSE.md` | Лицензия |
| `run.sh` | Запуск демона из корня: `PYTHON_GIL=0`, `ACONSOLE_*`; `--restart` шлёт SIGTERM, ждёт `ACONSOLE_STOP_TIMEOUT` и только затем SIGKILL |
| `.venv/` | Локальное окружение CPython 3.15t. В git не входит |
| `.gitignore` | В том числе кэши инструментов и содержимое `aconsole_prototype/pack/` |

Каталоги `.hypothesis/`, `.import_linter_cache/`, `.pytest_cache/`, `.ruff_cache/` — временные кэши прогонов. В структуру проекта они не входят и в git не коммитятся.

## Базы

`data/` — постоянные базы демона (ARCH-03, Gate 2, Note DB Architecture). В git хранится только структура каталога (`data/projects/.gitkeep`): живые базы меняются во время работы демона и содержат локальные пути, поэтому `.gitignore` их исключает. Каталог базы проекта демон выводит из `ACONSOLE_SETTINGS_DB`: `<каталог settings.db>/projects/<project_id>/state.db`. База, созданная прежними сборками в корне проекта, переносится туда при первом открытии.

| Путь | Контур |
|---|---|
| `data/settings.db` | Контур 1, SQLCipher, E0: настройки, реестр проектов, профили агентов, квоты, установленные расширения и включённые проверки |
| `data/projects/<id>/state.db` | Контур 2, SQLite WAL, E1: сессии, H-DAG, квитанции, граф кода, база знаний, ревизии, запуски и отчёты анализа |
| `data/extensions/` | Рабочий каталог расширений E0: `packages/<sha256>`, кеш внешнего TUF-каталога и helper песочницы. Создаётся демоном, в git не входит |
| `$XDG_RUNTIME_DIR/aconsole/cache.db` | Контур 3, tmpfs, потолок 64 МиБ: AST-скелеты, кэш линтеров и ворот. На диск `data/` не пишется |

Базы проектов создаются при первом открытии проекта из веб-клиента или через `ACONSOLE_PROJECT_ROOT`.

## Расширения

Исходники пяти стартовых пакетов — `aconsole_prototype/extensions/`. `scripts/build_extensions.py` собирает ZIP и `bundle.json` с SHA-256, `scripts/build.sh` вкладывает их в wheel через `hatch_build.py`; установка идёт без сети. Внешний TUF-каталог собирает `extension_catalog.py`. Устройство, протокол и хранение — [docs/10_PROJECT_STATE.md](docs/10_PROJECT_STATE.md).

## Приложение

Исходники лежат в `aconsole_prototype/src/`. Импорт совпадает с папкой слоя: `domain`, `core`, `bootstrap`, `contracts`, `application`, `infrastructure`, `presentation`. Отдельного каталога `aconsole` нет.

| Путь | Что там | Откуда требование |
|---|---|---|
| `aconsole_prototype/src/core/` | Shared Kernel: ошибки AIP-193, IdGenerator, PathSanitizer, JsonSerializer | ARCH-01, FGate 1+6 |
| `aconsole_prototype/src/domain/` | Чистый домен: 5 автоматов, H-DAG, политики разрешений и квот, ActionableFinding | ARCH-02, ARCH-04, FGate 1+6 |
| `aconsole_prototype/src/application/` | Порты inbound/outbound, сценарии, управление расширениями, чтение состояния, проектный контекст снимка и подготовка контекста (`context/`) | FGate 1+6, стиль MediatR, CHANGELOG 0.2.14 и 0.2.16 |
| `aconsole_prototype/src/infrastructure/` | Реализации портов: `agents`, `ast`, `attachments`, `extensions`, `git`, `index`, `persistence`, `pty`, `quality`, `research`, `runtime`, `security`, `vault` | ARCH-03 |
| `aconsole_prototype/src/contracts/` | Схемы msgspec, каталоги RPC и MCP, DTO анализа, расширений и управления проектами, источник генерации TypeScript | CTR-01…CTR-05, CHANGELOG 0.2.16 |
| `aconsole_prototype/src/bootstrap/` | Composition root, эшелоны E0–E3, службы расширений, анализ проекта, доступ CLI, реестр открытых проектов, их закрытие и простой | ARCH-05, CHANGELOG 0.2.14 и 0.2.16 |
| `aconsole_prototype/src/presentation/interfaces/` | Контракты MVP: IViewChannel, IPresenter, IMcpTool, IEventRing | FGate 1+6, Note UI |
| `aconsole_prototype/src/presentation/transport/` | WebSocket, RPC, PTY-мультиплексор, управляющее соединение и приём hook-событий | CTR-01, FGate 3+9, Gate 9, CHANGELOG 0.2.16 |
| `aconsole_prototype/src/presentation/mcp/` | Lean MCP и фильтрация инструментов по режиму | FGate 8, Gate 8 |
| `aconsole_prototype/src/presentation/client/` | Passive View: Vite, strict TypeScript, xterm.js, диагностика, расширения, карточка проектов и «Рядом» | Note UI, Gate 10, CHANGELOG 0.2.14–0.2.16 |
| `aconsole_prototype/extensions/` | Исходники пяти стартовых пакетов: Ruff, Pyright, Vulture, Python Profiler, pre-commit | CHANGELOG 0.2.14 и 0.2.15 |
| `aconsole_prototype/hatch_build.py` | Хук wheel: встроенный `bundle.json` и пакеты в `bootstrap/starter_extensions` | CHANGELOG 0.2.15 |
| `aconsole_prototype/tests/unit/` | Модульные тесты слоёв core, domain, contracts, bootstrap, infrastructure, включая анализ, запуск расширений, изоляцию и закрытие проектов | Gate 0, Gate 1+6, CHANGELOG 0.2.14–0.2.16 |
| `aconsole_prototype/scripts/ci.sh` | Прогон CI в формате журнала GitHub Actions | FGate 1+6, пункт F1-10 в `description.html` |
| `aconsole_prototype/scripts/check.sh` | Тот же прогон и запись `.project/docs/iterations/ITER-F1.md` | F1-10 |
| `aconsole_prototype/scripts/build.sh` | Стартовые пакеты, wheel и сборка клиента в `pack/` | каталог `pack/`, CHANGELOG 0.2.15 |
| `aconsole_prototype/scripts/build_extensions.py` | ZIP-пакеты пяти анализаторов, `bundle.json` и кеш загрузок в `pack/extensions/` | CHANGELOG 0.2.14 и 0.2.15 |
| `aconsole_prototype/scripts/extension_artifacts.py` и `.json` | Закреплённые по хешу загрузки Ruff, Pyright, Vulture, pre-commit и Node | CHANGELOG 0.2.15 |
| `aconsole_prototype/scripts/extension_catalog.py` | Ключи, сборка и подпись внешнего TUF-каталога, продление метаданных | `docs/10_PROJECT_STATE.md` |
| `aconsole_prototype/scripts/clear_cache.py` | Снятие кэша инструментов вручную | — |
| `aconsole_prototype/pack/` | Wheel со встроенным каталогом, статика клиента, ZIP-пакеты и `bundle.json` расширений. В git остаётся только `.gitkeep` | — |
| `aconsole_prototype/pyproject.toml` | Пакет `aconsole`, зависимости, ruff, basedpyright, pytest, import-linter, сборка wheel и хук `hatch_build.py` | CHANGELOG 0.2.15 |
| `aconsole_prototype/main.py` | Запуск демона через `bootstrap.daemon.main` | — |

Зависимости идут к `domain` и `core`. `presentation` и `infrastructure` друг друга не импортируют. `domain` не импортирует внешние слои и сторонние библиотеки. Оба правила записаны в import-linter. `bootstrap` собирает граф объектов.

## Досье `.project/version 0.1.x`

| Файл | Содержание |
|---|---|
| `note.md` | Архитектура, процесс и взаимодействие 0.1.5+a |
| `0.2-answers.md` | Ответы на вопросы разбора донора |
| `0.2-decisions.md` | Решения 0.2 по донору |
| `0.2-schemas.md` | Схемы и API донора, снимки MCP tools/list |
| `0.2-ui.md` | Аудит UI 0.1.5+a |
| `0.2-ux-audit.md` | UX-аудит 0.1.5+a |

## Досье `.project/version 0.2.x`

| Файл | Содержание |
|---|---|
| `description.html` | Фаза 1: каркас, структура, домен. Исходное дерево со старыми путями |
| `Gate 0 Checklist.md` | Базис, аудит техдолга, контрактный фриз |
| `Gate 1 Definition.md` | Ранняя спецификация пяти автоматов |
| `FGate 1 + 6.md` | Сводный текст фаз 1 и 6: слои, пять автоматов, H-DAG, эшелоны E0–E3 |
| `Gate 2 Checklist.md` | Три контура хранения, телеметрия токенов, QuotaPolicy |
| `Gate 3 Checklist.md` | Протоколы: схемы и реализация |
| `FGate 3 + 9.md` | WebSocket, PTY, нормализатор потока, адаптеры CLI |
| `Gate 4 Checklist.md` | ExecutionTarget, доверенный Git, барьер рисков |
| `Gate 5 Checklist.md` | Obscura, Perplexity, ChatGPT Web Instant, концепции |
| `Gate 6 Criteria.md` | H-DAG и снятие тупиков TD-HDG-RECOVERY-1. Сведено в FGate 1+6 |
| `Gate 7 Criteria.md` | step_begin, сжатие AST, стабилизация prompt cache |
| `Gate 8 Criteria.md` | Lean MCP и GateBlast |
| `FGate 8.md` | Качество, bwrap, локальный CI, Tachyon, CodeGraph, Obsidian Canvas |
| `Gate 9 Criteria.md` | Транспорт WebSocket и мультиплексор PTY |
| `Gate 10 Criteria.md` | Веб-интерфейс Vite + TypeScript + xterm.js |
| `Note UI.md` | Манифест 0.2.x: слои, экраны, эталонный код |
| `Note CLI Agents.md` | Подсистема CLI-агентов |
| `Note DB Architecture.md` | Архитектура баз |
| `Note Control Panel.md` | Индексация, хранилище, Obsidian, кэш |

Реестр кодов документов, на которые ссылаются ворота: [docs/00_INDEX.md](docs/00_INDEX.md). Отчёт прогона: [docs/iterations/ITER-F1.md](docs/iterations/ITER-F1.md).

## Старые пути в досье и где это лежит сейчас

| Как написано в досье | Живой путь | Импорт |
|---|---|---|
| `src/aconsole/<слой>/` | `aconsole_prototype/src/<слой>/` | `<слой>` |
| `ui/` | `aconsole_prototype/src/presentation/client/` | — |
| `ui/src/contracts/` | `aconsole_prototype/src/presentation/client/src/contracts/` | генерирует `scripts/gen_ts_contracts.py` |
| `tools/check.sh` и `tools/check_*.py` | `aconsole_prototype/scripts/` | пакет `scripts` для тестов |
| `tools/gen_ts_contracts.py` | `aconsole_prototype/scripts/gen_ts_contracts.py` | `scripts.gen_ts_contracts` |
| `tests/` | `aconsole_prototype/tests/` | — |
| `docs/` | `.project/docs/` | — |
| `pyproject.toml` в корне | `aconsole_prototype/pyproject.toml` | — |
| `src/aconsole/core/tools/` | `aconsole_prototype/src/core/tools/` | `core.tools` |

`core/tools` — утилиты ядра. `scripts/` — сборка и проверки, к работе демона не относятся.
