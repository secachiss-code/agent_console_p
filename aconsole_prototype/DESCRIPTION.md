# Каталог приложения AConsole

`aconsole_prototype/` — само приложение: демон `aconsoled` и пассивное представление на Vite. Репозиторий вокруг него хранит досье, реестр и метаданные сборки. Карта всего репозитория — `../.project/INDEX.md`. Этот файл описывает только данный каталог.

## INDEX.md и PROJECT.md

`INDEX.md` рядом — карта этого каталога. В нём перечислено, где лежит каждый слой C# MVP, какие тесты его закрывают, какой скрипт его проверяет и какой документ из `.project/` этот слой задаёт. Индекс не заменяет описание: он отвечает на вопрос «где». Зачем каталог устроен именно так — здесь.

`../.project/PROJECT.md` — рабочая инструкция AI-агента: активация `.venv`, команды `pytest`, `ruff`, `basedpyright` и `ci.sh`, архитектурные ограничения и критерий готовности. Прямой системный `python` может не содержать `pytest`; из этого каталога используй `source ../.venv/bin/activate` или `../.venv/bin/python`.

## main.py

`pyproject.toml` описывает пакет `aconsole`: зависимости, сборку wheel, ruff, basedpyright, pytest и import-linter. Файл лежит в этом каталоге, рядом с исходниками.

`main.py` запускает демон: вызывает `bootstrap.daemon.main`. Установленный скрипт `aconsoled` из `pyproject.toml` указывает на ту же функцию.

## src

Исходники по слоям Clean Architecture и C# MVP. Содержимое бывшего пакета `src/aconsole` лежит здесь напрямую, без второй папки `aconsole`.

Импорт совпадает с именем папки слоя: `from domain...`, `from bootstrap...`. Каталога `aconsole` внутри приложения нет. Сборка wheel кладёт слои в пакет дистрибутива `aconsole` и не включает `presentation/client`: клиент собирается отдельно.

Слои:

- `core/` — ядро без бизнес-сценариев. `errors/` — AconsoleError, ErrorCategory, ErrorCode (AIP-193). `tools/` — IdGenerator, PathSanitizer, JsonSerializer, JsonTextParser.
- `domain/` — домен без внешних библиотек и без импорта остальных слоёв. `enums/domain_enums.py` — общий словарь статусов. `entities/` — WorkSession, PlanTopology, PlanNode, NodeAttempt, ApprovalRecord и связанные StateBlock, FreezeContractItem, SessionApprovalRule. `graph/` — алгоритмы H-DAG. `policies/` — ScopePolicy, GateProfileValidator, QuotaPolicy. `quality/` — ActionableFinding.
- `application/` — сценарии. `interfaces/inbound/` и `interfaces/outbound/` — порты. `use_cases/` — по одному классу на сценарий.
- `infrastructure/` — реализации исходящих портов: `agents`, `ast`, `git`, `index`, `persistence`, `pty`, `research`, `runtime`, `security`, `vault`.
- `contracts/` — схемы msgspec и каталоги RPC/MCP. Из этих файлов `scripts/gen_ts_contracts.py` пишет TypeScript в клиент.
- `bootstrap/` — корень композиции: `daemon`, `app_container`, `wire_core`, реестр эшелонов E0–E3.
- `presentation/` — граница MVP. `interfaces/` — протоколы IViewChannel, IPresenter, IMcpTool, IEventRing. `client/` — бывший каталог `ui/`: Vite, `allowJs: false`, экраны в `src/{contracts,transport,store,presenters,views}`.

Зависимости идут к `domain` и `core`. `presentation` и `infrastructure` друг друга не импортируют. `domain` не импортирует внешние слои и сторонние библиотеки. `bootstrap` собирает граф объектов.

## tests

`tests/unit/` повторяет уже покрытые слои: `core`, `domain`, `contracts`, `bootstrap`. Тесты импортируют эти слои напрямую. Проверки гранулярности и сырого SQL импортируют модули из `scripts/`. В `pythonpath` pytest стоят `src` и `scripts`.

Строка `src/aconsole/app.py` в `tests/unit/domain/test_policies.py` — пример пути внутри проверяемого worktree, а не путь этого репозитория.

## scripts

Скрипты разработки. `clear_cache.py` запускается вручную. Тесты импортируют модули проверок из этого каталога.

- `ci.sh` — прогон CI. Шаги те же, что у задания GitHub Actions, и журнал размечен командами `::group::` и `::error::`: asyncio-preflight, GIL, ruff, basedpyright, import-linter, гранулярность, запрет сырого SQL, запрет JS в клиенте, `tsc --noEmit --strict`, pytest, клиентские тесты и e2e, сборка, релизные ворота G0–G10.
- `check.sh` — локальные ворота. Вызывает `ci.sh` и при успехе перезаписывает `.project/docs/iterations/ITER-F1.md`.
- `check_granularity.py` — один публичный класс на файл и потолок 200 строк в Python-исходниках `src`.
- `check_no_raw_sql.py` — сырой SQL только вне этого правила; каталог `persistence/` пропускается.
- `check_no_js.py` — в `presentation/client/src` нет файлов `.js`, `.jsx`, `.tsx`.
- `gen_ts_contracts.py` — TypeScript-контракты из `src/contracts`.
- `build.sh` — wheel демона и production-сборка клиента в `pack/`.
- `clear_cache.py` — кэш инструментов (`__pycache__`, `.pytest_cache`, `.ruff_cache`, `.hypothesis`, `.import_linter_cache`, `.vite` и соседние). `start` проверяет, есть ли он, и удаляет найденное. `stop` удаляет снова. `data/`, `pack/` и `.venv` не трогает.

## pack

Сюда попадает результат сборки: wheel пакета `aconsole` и каталог `presentation/` после `vite build`. Это продукты компиляции. В git хранится `.gitkeep`; сами архивы и статика перечислены в `.gitignore`.

## Связь с остальным репозиторием

Решения и ворота, по которым собран этот каталог, лежат в `../.project/`. Коды документов — в `../.project/docs/00_INDEX.md`. Описание самого контейнера работы — `../.project/DESCRIPTION.md`.

Постоянные базы демона лежат в `../data/`: `settings.db` и `projects/<id>/state.db`. `cache.db` остаётся в `$XDG_RUNTIME_DIR/aconsole/` на tmpfs.
