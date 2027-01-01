# WARNING

## Состояние на 0.2.41

### Принятые риски

- **Вход в демон.** Любой процесс на этом компьютере, которому доступен порт, может подделать заголовки браузера, получить cookie и управлять терминалами и разрешениями. Защищены только чужие сайты: проверяются `Host`, `Origin` и `Sec-Fetch-Site`. Решение владельца от 2027-01-01 — оставить как есть.
- **Режим «Разрешать».** Команды со скрытым содержимым (`$(...)`, обратные кавычки, heredoc, `eval`) выполняются без разбора, и встроенные отказы их не видят. Не разбираются и `python -c`, `ssh`, `watch`, скрипты из файла.
- **Codex в исправлениях** может запускать команды: отдельного запрета у него нет. Его ограничивает собственная песочница — запись только в копию, без сети.
- **Концепции.** Чтение файла для веб-модели в `concept_tools.py` не проверяет, хранит ли файл секреты.

### Ограничения

- Политика разбирает текст команды. Ссылки на диске проверяются в момент запроса, поэтому подмена ссылки между вопросом и запуском не видна.
- Индекс не разрешает импорты TypeScript и рассчитан на 10 000 файлов.
- `code_index_store.py` и ещё несколько модулей длиннее 200 строк записаны в baseline.
- Документы ворот G3–G9 и [дизайн тестов](04_TEST_DESIGN.md) описывают сценарии, вынесенные из `main` в 0.2.41. Релизные тесты `test_g3_*`–`test_g9_*` удалены вместе с ними.

## Состояние на 0.2.21

- На 0.2.21 этапы `scripts/ci.sh` проходят: pytest без GIL (978), SQLCipher (9), G1 (5), клиент (152), e2e (13), сборка, стартовые пакеты (3), e2e кандидата (8), релизные ворота и smoke. Вопросы агентов к веб-моделям и работа модели над концепцией вживую не проверены. Утверждения плана и раздачи шагов агентам в интерфейсе нет.
- На 0.2.20 этапы `scripts/ci.sh` проходят: pytest без GIL (972), SQLCipher (9), G1 (5), клиент (152), e2e (12), сборка, стартовые пакеты (3), e2e кандидата (7), релизные ворота и smoke. Панель «Web» проверена в аккаунтах Gemini, Perplexity и Z.ai; Kimi, DeepSeek, ChatGPT и Claude — нет.
- На 0.2.19 `scripts/ci.sh` проходит целиком: pytest без GIL (958), SQLCipher (9), G1 (5), клиент (152), e2e (10), сборка, стартовые пакеты (3), e2e кандидата (5), релизные ворота и smoke. Стартовые пакеты проверяются только после сборки, чтобы не взять старые из `pack/extensions`.
- Цели времени диагностики заданы для 10 000 файлов. На 50 000 файлов и 100 000 замечаний при четырёх клиентах p95 сводки — до 1,7 с, страницы — до 1,1 с.
- Импорты TypeScript в связях файлов не разрешаются.
- На 0.2.18 `scripts/ci.sh` проходит целиком: pytest без GIL (917), SQLCipher (9), G1 (5), клиент (152), e2e (10), сборка, стартовые пакеты (2), e2e кандидата (5), релизные ворота и smoke.
- На 0.2.17 `scripts/ci.sh` проходит целиком: pytest без GIL (917), SQLCipher (9), G1 (5), клиент (152), e2e (9), сборка, стартовые пакеты (2), e2e кандидата (4), релизные ворота и smoke.
- На 0.2.16 `scripts/ci.sh` проходит целиком: pytest без GIL (915), SQLCipher (9), G1 (5), клиент (152), e2e (9), сборка, стартовые пакеты, e2e кандидата (4), релизные ворота и smoke.
- На 0.2.14 `scripts/ci.sh` проходил целиком: asyncio-preflight, GIL, ruff, basedpyright, import-linter, гранулярность по baseline, запрет сырого SQL, запрет JS, `tsc --noEmit --strict`, pytest без GIL (911), SQLCipher (9), release G1 (5), клиентские тесты (148), e2e (6), сборка, стартовые пакеты в песочнице, e2e собранного кандидата и релизные ворота G0–G10.
- 0.2.15 добавляет встроенный каталог из `bundle.json`: `scripts/build.sh` собирает пять пакетов до wheel, `hatch_build.py` вкладывает их в `bootstrap/starter_extensions`, `ci.sh` проверяет установку из собранного кандидата. Сборка wheel и unit-тесты стартовых пакетов проходят; тестов собирается 912 pytest, 148 клиентских и 7 e2e. Полный `scripts/ci.sh` на 0.2.15 отдельно не перезапускался.
- `check_granularity.py` с [baseline](../../aconsole_prototype/scripts/granularity-baseline.txt) зелёный. Без baseline он показывает накопленный долг; таблица ниже — срез 0.2.3 и остаётся ориентиром.
- `check_no_raw_sql.py` на текущем дереве зелёный. Раздел T10 ниже — историческое свидетельство той ревизии.
- Полный pytest в одном процессе сохраняет известное загрязнение release G1; CI запускает G1 отдельным процессом и в профиле без GIL.

## Исторический срез 0.2.3

Ниже сохранены результаты исходной ревизии 0.2.0. Изменения 0.2.1–0.2.3 перечислены в [истории изменений](../CHANGELOG.md).

- Проверка гранулярности в CI сравнивает текущий вывод с [baseline](../../aconsole_prototype/scripts/granularity-baseline.txt). Ручной запуск без baseline показывает весь долг.
- Четыре docstring и вызов Git больше не дают ложных срабатываний raw SQL. Проверка сохраняет контроль SQL-литералов и вызовов известного интерфейса БД.
- Обработка Rust, TypeScript и C# через tree-sitter сериализована вместе с обходом дерева. Особенности установки grammar-пакетов на 3.15t сохраняются.
- G1 запускается в отдельном процессе. Проверки, в которых pytest создаёт SQLite-соединение или изменяемое дерево на этапе фикстуры, исполняются на владеющем потоке.
- Явный resync будит простаивающий WebSocket. Проверка релизной изоляции по-прежнему требует bubblewrap и развёрнутого runtime image.

## Большие модули

`scripts/check_granularity.py` без `--baseline` остаётся красным на уже существующих файлах; CI сравнивает вывод с baseline и проходит. Проверка общая для `src/`, поэтому её статус не относится к отдельной карточке. T04 (`read_app_snapshot.py`, `snapshot_dto.py`, `test_t04.py`) в нарушения не попадает.

| Файл | Нарушение |
|---|---|
| `aconsole_prototype/src/infrastructure/ast/ast_compressor.py` | 316 строк; публичные классы `InvalidPythonModule`, `ParsedPythonModule` |
| `aconsole_prototype/src/infrastructure/git/checkpoint_restore_adapter.py` | 630 строк; публичные классы `PlanEntry`, `RestorePlan`, `CheckpointRestoreAdapter` |
| `aconsole_prototype/src/infrastructure/index/csharp_symbol_parser.py` | 428 строк |
| `aconsole_prototype/src/infrastructure/index/file_scanner.py` | публичные классы `FileStamp`, `ScanDelta` |
| `aconsole_prototype/src/infrastructure/index/python_symbol_parser.py` | 380 строк; публичные классы `Symbol`, `ImportRef`, `Diagnostic`, `ParseResult` |
| `aconsole_prototype/src/infrastructure/index/rust_symbol_parser.py` | 615 строк |
| `aconsole_prototype/src/infrastructure/index/typescript_symbol_parser.py` | 746 строк; запрещённый `cast` |
| `aconsole_prototype/src/infrastructure/persistence/code_index_store.py` | 1077 строк; публичные классы `CodeSymbol`, `CodeEdge`, `FileIndex`, `CodeSearchHit`, `CodeIndexStore`; запрещённый `cast` |
| `aconsole_prototype/src/infrastructure/persistence/project_db_registry.py` | 338 строк; публичные классы `ProjectResources`, `ProjectDbRegistry` |
| `aconsole_prototype/src/presentation/transport/pty_coalescer.py` | публичные классы `TimerHandle`, `Clock`, `PtyCoalescer` |

На контракты и тесты T04 эти нарушения не влияют.

## Гранулярность: карточка и общий baseline

`check_granularity.py` всегда сканирует весь `src/` и не умеет ограничиваться файлами одной карточки. Поэтому его `exit 1` — это состояние общего baseline из раздела «Большие модули», а не автоматический признак нарушения в последней правке. Для приёмки карточки вывод проверки фильтруют по её файлам:

```bash
python scripts/check_granularity.py 2>&1 \
  | grep -E 'register_plan_addition|plan_addition_dto|plan_uow|plan_repository|plan_writer' \
  || true
```

H10 (коммит `9910670`) в общий список не попадает: `register_plan_addition.py` — 108 строк, protocol — 43, DTO — 32, `plan_uow.py` — 166, `plan_repository.py` — 153, `plan_writer.py` — 137. Тест `tests/acceptance/g6/test_h10.py` (264 строки) вне области скрипта: он проверяет только `src/`. Общий `exit 1` останется, пока не разобраны модули из таблицы выше; это же ограничение зафиксировано в `.project/docs/plan/evidence/h10.txt`.

## T10: гранулярность и raw SQL baseline

T10 (коммит `11ad82b`) в общий список нарушений не попадает. Все файлы цели ниже предела в 200 строк и проходят правило одного публичного класса: `apply_session_approval_rule.py` — 142 строки, `apply_session_approval_rule_dto.py` — 179 (суффикс `_dto.py` разрешает несколько типов), `apply_session_approval_rule_protocol.py` — 22, `apply_session_approval_rule_values.py` — 156, `session_approval_rule.py` — 56, `approval_rule_repository.py` — 154, `approval_rule_sql.py` — 21. Тест `tests/acceptance/g3/test_t10.py` (212 строк) вне области скрипта: он проверяет только `src/`.

```bash
python scripts/check_granularity.py 2>&1 \
  | grep -E 'apply_session_approval_rule|approval_rule|session_approval_rule' \
  || true
```

`check_no_raw_sql.py` тоже сканирует весь `src/`; на ревизии T10 общий baseline был красным на посторонних файлах: `application/use_cases/route_model_profile.py`, `application/use_cases/schedule_ready_node.py`, `infrastructure/agents/cursor_event_dto.py`, `infrastructure/agents/cursor_screen.py` и `infrastructure/git/trusted_git_runner.py`. В файлах T10 замечаний нет: SQL вынесен в `infrastructure/persistence/approval_rule_sql.py`, который скрипт пропускает по пути `persistence`. Для приёмки карточки вывод обеих проверок фильтруют по файлам T10; на ревизии T10 общий `exit 1` оставался из-за посторонних файлов. Начиная с 0.2.10 проверка проходит целиком, в том числе на 0.2.14. Это ограничение зафиксировано в `.project/docs/plan/evidence/t10.txt`.

## B05: SIGTERM, гранулярность и общий pytest

B05 (коммит `99bacf4`) не добавляет новых нарушений в общий baseline. Целевые файлы: `daemon.py` — 97 строк, `shutdown_lifecycle.py` — 198, `shutdown_protocol.py` — 35, `app_container.py` — 149, `e0_runtime.py` — 161, `loopback_gateway.py` — 200, `diagnostic_lifecycle.py` — 191, `feature_lifecycle.py` — 165, `project_lifecycle.py` — 199, `ingest_lifecycle.py` — 200. Файлы ровно на 200 строк проходят проверку `> 200`; запас у `project_lifecycle.py` и `shutdown_lifecycle.py` минимальный, дальнейший рост нужно выносить в support-модуль. `check_granularity.py` и `check_no_raw_sql.py` остаются красными только на посторонних файлах из разделов выше; фильтр по файлам B05 замечаний не даёт.

`tests/acceptance/g10/test_b05.py` намеренно отправляет `SIGTERM` собственному pytest-процессу, чтобы проверить реальный обработчик сигнала. Тест помечен `thread_unsafe`: его нельзя запускать параллельно с другими тестами в одном процессе. Обработчики SIGINT/SIGTERM ставятся через работающий event loop и снимаются в `finally`; после теста восстанавливается поведение процесса по умолчанию.

Полный `python -m pytest -q -o addopts=''` на этой ревизии даёт `751 passed, 2 failed`: оба падения — известный baseline G1 из раздела «Полный pytest и release G1» (GIL включён после `sqlcipher3`, а E1–E3 модули уже импортированы acceptance-тестами). B05-тесты в этом прогоне проходят. Изолированная проверка ядра:

```bash
PYTHON_GIL=0 python -m pytest tests/release/test_g1_kernel.py -q -o addopts=''
# 5 passed
```

Приёмка B05 отдельно: `python -m pytest tests/acceptance -q -o addopts=''` — `696 passed`; целевой тест — `4 passed`. Это же ограничение зафиксировано в `.project/docs/plan/evidence/b05.txt`.

## Окружение

Активное окружение — CPython 3.15.1 free-threading (`3.15t`). Для индексатора зафиксированы `tree-sitter==0.27.0`, `tree-sitter-c-sharp==0.24.0`, `tree-sitter-rust==0.24.2` и `tree-sitter-typescript==0.23.2`. На PyPI для них нет готовых колёс с тегом `cp315t`: Rust, TypeScript и C# приходится собирать из sdist. Штатные `setup.py` этих пакетов включают `Py_LIMITED_API`/тег `abi3`, несовместимые с free-threaded сборкой, поэтому для установки в текущем окружении stable ABI был отключён вручную. Чистая переустановка на `3.15t` требует компилятора (`cc`) и той же правки сборочных настроек grammar-пакетов; иначе `uv`/`pip` не найдут совместимое колесо.

GIL без переменной окружения снова включают три расширения без `Py_mod_gil`: `sqlcipher3._sqlite3`, `tree_sitter_rust._binding` и `tree_sitter_typescript._binding`. Поэтому `run.sh` с 0.2.2 запускает демон с `PYTHON_GIL=0`, как CI-профиль; режим виден в `/health → runtime` и в стартовой строке. Правила изоляции этих расширений и план их снятия — в [09 — Работа без GIL](09_FREE_THREADING.md).

### Полный pytest и release G1

Полный `python -m pytest -q` из `aconsole_prototype/` не является чистым прогоном release-ворот: `tests/release/test_g1_kernel.py` выполняется в том же процессе после acceptance-тестов. Загрузка `sqlcipher3._sqlite3` (а также tree-sitter без `PYTHON_GIL=0`) включает GIL с предупреждением интерпретатора, поэтому `test_gil_is_disabled_for_the_kernel_gate` падает на проверке `sys._is_gil_enabled() is False`. Дополнительно E0-тест видит уже импортированные acceptance-кодом модули E1–E3, например `infrastructure.persistence.sqlite_writer_thread`, и падает на `loaded == ()`. Это загрязнение общего процесса, а не регрессия отдельной карточки.

То же ограничение действует и для всего каталога `tests/release` в одном процессе: release-модули G2/G3/G6/G9 сами импортируют E1-модули и/или поднимают SQLCipher до проверки G1. Прогон `python -m pytest tests/release -q -o addopts=''` после появления G3 даёт два падения G1 (`sys._is_gil_enabled()` и `loaded == ()`), хотя целевая команда G3 остаётся зелёной. Для приёмки карточки запускать acceptance отдельно: `python -m pytest tests/acceptance` на ревизии `17ef80c` даёт `451 passed` (ожидаемое предупреждение sqlcipher3 о GIL). Release G1 проверять в отдельном процессе в CI-профиле с `PYTHON_GIL=0`; обычный полный прогон в текущем окружении сохраняет эти два падения.

### G3: resync на простаивающем соединении

Ворота G3 на кандидате `b539910235dfdfbce480b00d32534159813ef670` зелёные: `164 passed`, включая `tests/acceptance/g3` и `tests/release/test_g3_protocols.py`. Однако доказательство W01 в сквозном тесте построено на реальном переполнении PTY-очереди (`pty_capacity=2`), а не на прямом `WsGateway.publish_resync()`. Прямой вызов на уже простаивающем WebSocket не доставил `events.resync` за 5 секунд: `request_resync()` поднимает `_wakeup`, но `BoundedFrameQueues.next()` просыпается, очищает событие и снова засыпает, потому что проверяет только очереди кадров, а не `_resync_reason`. Уведомление уходит только после следующего control/PTY кадра, когда send loop снова вызывает `_announce_resync_once()`.

Практические границы:

- штатное доказательство resync — переполнение очереди или другой реальный кадр, после которого send loop вызывает `_announce_resync_once()`;
- если `publish_resync()` нужен как самостоятельный сигнал, сначала исправить пробуждение/возврат `BoundedFrameQueues.next()` и добавить отдельный тест;
- текущий G3-отчёт не считает прямой `publish_resync()` подтверждённым; W01 подтверждён через `pty_overflow` в `.project/docs/plan/evidence/g3-provenance.json`.

### G9: live CLI и изоляция

Live-smoke G9 запускает установленные CLI напрямую, а не через `distrobox`-обёртки: в текущем окружении `distrobox-enter` не находит container manager и обёртки `claude`, `codex`, `cursor-agent` завершаются ошибкой. Прямые бинарники этих CLI доступны и успешно проходят `--version` через `AgentLauncher`/`PtyManager`; это фиксируется в `.project/docs/plan/evidence/g9.txt` и `g9-provenance.json`.

`bubblewrap` и deployment runtime image в окружении отсутствуют. Поэтому live-lane G9 проверяет публичный запуск, env allowlist, вывод, exit и reap на реальных CLI, но фактическое mount/network-пространство наблюдает как local-subprocess, а не как `AgentTarget`-песочницу. Целевой план (`/work`, private network, env) сохраняется в evidence, однако изоляцию live-процесса нужно подтверждать отдельно на релизной машине с рабочим bubblewrap; G9 сам по себе не заменяет проверку изоляции G4.

