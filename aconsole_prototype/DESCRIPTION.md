# Каталог приложения AConsole

`aconsole_prototype/` — само приложение: демон `aconsoled` и пассивное представление на Vite. Репозиторий вокруг него хранит досье, реестр и метаданные сборки. Карта всего репозитория — `../.project/INDEX.md`. Этот файл описывает только данный каталог.

## INDEX.md и PROJECT.md

`INDEX.md` рядом — карта этого каталога. В нём перечислено, где лежит каждый слой C# MVP, какие тесты его закрывают, какой скрипт его проверяет и какой документ из `.project/` этот слой задаёт. Индекс не заменяет описание: он отвечает на вопрос «где». Зачем каталог устроен именно так — здесь.

`../.project/PROJECT.md` — рабочая инструкция AI-агента: активация `.venv`, команды `pytest`, `ruff`, `basedpyright` и `ci.sh`, архитектурные ограничения и критерий готовности. Прямой системный `python` может не содержать `pytest`; из этого каталога используй `source ../.venv/bin/activate` или `../.venv/bin/python`.

## main.py

`pyproject.toml` описывает пакет `aconsole`: зависимости, сборку wheel, ruff, basedpyright, pytest и import-linter. Файл лежит в этом каталоге, рядом с исходниками.

`main.py` запускает демон: вызывает `bootstrap.daemon.main`. Установленный скрипт `aconsoled` из `pyproject.toml` указывает на ту же функцию.

`hatch_build.py` — хук сборки wheel: при заданном `ACONSOLE_BUILD_EXTENSIONS` кладёт `bundle.json` и ZIP-пакеты стартовых анализаторов в `bootstrap/starter_extensions`. Поэтому установленный демон видит встроенный каталог без внешнего сервера.

Демон держит несколько проектов одновременно: карточка в левой панели выбирает видимый проект, агенты и проверки остальных продолжают работу. Устройство, лимиты и автозакрытие — `../.project/docs/11_MULTI_PROJECT.md`.

## src

Исходники по слоям Clean Architecture и C# MVP. Содержимое бывшего пакета `src/aconsole` лежит здесь напрямую, без второй папки `aconsole`.

Импорт совпадает с именем папки слоя: `from domain...`, `from bootstrap...`. Каталога `aconsole` внутри приложения нет. Сборка wheel кладёт слои в пакет дистрибутива `aconsole`, вкладывает каталог стартовых расширений и не включает `presentation/client`: клиент собирается отдельно.

Слои:

- `core/` — ядро без бизнес-сценариев. `errors/` — AconsoleError, ErrorCategory, ErrorCode (AIP-193). `tools/` — IdGenerator, PathSanitizer, JsonSerializer, JsonTextParser.
- `domain/` — домен без внешних библиотек и без импорта остальных слоёв. `enums/domain_enums.py` — общий словарь статусов. `entities/` — WorkSession, PlanTopology, PlanNode, NodeAttempt, ApprovalRecord и связанные StateBlock, FreezeContractItem, SessionApprovalRule. `graph/` — алгоритмы H-DAG. `analysis/` — типы живого состояния, ключи целей проверок и сравнение с точкой сессии. `policies/` — ApprovalPolicy (режимы, риски, правила), ScopePolicy, GateProfileValidator, QuotaPolicy, PaceVerdict. `quality/` — ActionableFinding.
- `application/` — сценарии. `interfaces/inbound/` и `interfaces/outbound/` — порты, включая установку расширений и чтение состояния проекта. `use_cases/` — по одному классу на сценарий, в том числе `manage_extensions`, `read_project_state` и `project_state_summary`. `context/` — AST-сжатие, бюджеты токенов, стабилизация prompt cache, редакция секретов.
- `infrastructure/` — реализации исходящих портов: `agents`, `ast`, `attachments`, `extensions` (встроенный каталог, внешний TUF, пакеты и песочница), `git`, `index`, `persistence`, `pty`, `quality`, `research`, `runtime`, `security`, `vault`.
- `contracts/` — схемы msgspec и каталоги RPC/MCP, включая команды анализа, расширений и состояния проекта. Из этих файлов `scripts/gen_ts_contracts.py` пишет TypeScript в клиент.
- `bootstrap/` — корень композиции: `daemon`, `app_container`, `wire_core`, реестр эшелонов E0–E3, браузерные сервисы, `extension_services`, очередь анализа `project_analysis`/`analysis_coordinator`, доступ агентов `project_access`, реестр открытых проектов `browser_projects` с закрытием `project_closing` и простоем `project_idle`.
- `presentation/` — граница MVP. `interfaces/` — протоколы IViewChannel, IPresenter, IMcpTool, IEventRing. `transport/` — WebSocket, RPC, PTY-мультиплексор и приём hook-событий. `mcp/` — Lean MCP. `client/` — бывший каталог `ui/`: Vite, `allowJs: false`, экраны в `src/{contracts,transport,store,presenters,views}`; в store — сессия, очередь запросов разрешений и подписчик состояния проекта, в views — оболочка с вкладками проектов (`workbench`), проект, сессии, терминал, панели рабочей зоны, «Расширения», «Диагностика» и маячки сессии.

Зависимости идут к `domain` и `core`. `presentation` и `infrastructure` друг друга не импортируют. `domain` не импортирует внешние слои и сторонние библиотеки. `bootstrap` собирает граф объектов.

## extensions

`extensions/{ruff,pyright,vulture,python-profiler,pre-commit}/` — исходники пяти стартовых пакетов анализаторов: `extension.toml` с манифестом проверок и `bin/run`. `scripts/build_extensions.py` собирает ZIP для `linux-x86_64` и `linux-aarch64`, кладёт их вместе с `bundle.json` в `pack/extensions/` и кеширует загрузки в `pack/extension-downloads/`. `scripts/build.sh` вызывает эту сборку до wheel, а `hatch_build.py` вкладывает `bundle.json` и архивы в `bootstrap/starter_extensions`. Для запуска из дерева `run.sh` задаёт `ACONSOLE_BUNDLED_EXTENSIONS_DIR=pack/extensions`; установленный wheel читает встроенный каталог сам. Внешний TUF-каталог остаётся отдельным вариантом поставки.

## tests

`tests/unit/` повторяет уже покрытые слои: `core`, `domain`, `contracts`, `bootstrap`, `infrastructure`. В `bootstrap` проверяются жизненный цикл проекта и анализа, доступ CLI к состоянию, установка всех пяти стартовых пакетов из `bundle.json` и `run.sh --restart`; в `infrastructure` — пакеты расширений, их запуск в песочнице, чтение состояния и учёт расхода. Тесты импортируют эти слои напрямую. Проверки гранулярности и сырого SQL импортируют модули из `scripts/`. В `pythonpath` pytest стоят `src` и `scripts`. Клиентский e2e `starter_extensions.e2e.ts` проходит тот же путь на собранном wheel.

Строка `src/aconsole/app.py` в `tests/unit/domain/test_policies.py` — пример пути внутри проверяемого worktree, а не путь этого репозитория.

## scripts

Скрипты разработки. `clear_cache.py` запускается вручную. Тесты импортируют модули проверок из этого каталога.

- `ci.sh` — прогон CI. Шаги те же, что у задания GitHub Actions, и журнал размечен командами `::group::` и `::error::`: asyncio-preflight, GIL, ruff, basedpyright, import-linter, гранулярность, запрет сырого SQL, запрет JS в клиенте, `tsc --noEmit --strict`, pytest, клиентские тесты и e2e, сборка со стартовыми пакетами, проверка стартовых пакетов, e2e собранного кандидата и релизные ворота G0–G10.
- `check.sh` — локальные ворота. Вызывает `ci.sh` и при успехе перезаписывает `.project/docs/iterations/ITER-F1.md`.
- `check_granularity.py` — один публичный класс на файл и потолок 200 строк в Python-исходниках `src`.
- `check_no_raw_sql.py` — сырой SQL только вне этого правила; каталог `persistence/` пропускается.
- `check_no_js.py` — в `presentation/client/src` нет файлов `.js`, `.jsx`, `.tsx`.
- `gen_ts_contracts.py` — TypeScript-контракты из `src/contracts`.
- `build.sh` — стартовые пакеты, wheel демона и production-сборка клиента в `pack/`.
- `build_metadata.py` — общий build ID, `build.json` и `SHA256SUMS` для wheel и bundle.
- `build_extensions.py` — пять стартовых пакетов, `bundle.json` и кеш загрузок в `pack/extensions/`.
- `extension_artifacts.py` и `extension_artifacts.json` — закреплённые по хешу загрузки Ruff, Pyright, Vulture, pre-commit и Node.
- `extension_catalog.py` — ключи, сборка и подпись внешнего TUF-каталога, продление метаданных.
- `probe_asyncio.py` — preflight asyncio в `ci.sh`.
- `clear_cache.py` — кэш инструментов (`__pycache__`, `.pytest_cache`, `.ruff_cache`, `.hypothesis`, `.import_linter_cache`, `.vite` и соседние). `start` проверяет, есть ли он, и удаляет найденное. `stop` удаляет снова. `data/`, `pack/` и `.venv` не трогает.

## pack

Сюда попадает результат сборки: wheel пакета `aconsole` со встроенным `bootstrap/starter_extensions`, каталог `presentation/` после `vite build`, `extensions/` с ZIP-пакетами и `bundle.json`, а также `extension-downloads/` с кешем закреплённых загрузок. Это продукты компиляции. В git хранится `.gitkeep`; сами архивы, кеш и статика перечислены в `.gitignore`.

## Связь с остальным репозиторием

Решения и ворота, по которым собран этот каталог, лежат в `../.project/`. Коды документов — в `../.project/docs/00_INDEX.md`. Живое состояние проекта и расширения — `../.project/docs/10_PROJECT_STATE.md`. Описание самого контейнера работы — `../.project/DESCRIPTION.md`.

Постоянные базы демона лежат в `../data/`: `settings.db` и `projects/<id>/state.db`. Установленные пакеты анализаторов, кеш внешнего TUF-каталога и helper песочницы — в `../data/extensions/`. `cache.db` остаётся в `$XDG_RUNTIME_DIR/aconsole/` на tmpfs.
