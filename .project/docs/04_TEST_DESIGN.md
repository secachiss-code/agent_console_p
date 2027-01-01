# Тест-дизайн AConsole 0.2.0

> С 0.2.41 сценарии ворот G3–G9 (H-DAG, Gate Blast, Lean MCP, исследования, Canvas) вынесены из `main` вместе с их релизными тестами; прежнее состояние — тег `before-dead-code-removal`. Действующий набор проверок описан в [INDEX.md приложения](../../aconsole_prototype/INDEX.md).

Тесты пишет модель, отличная от модели реализации. Источник сценариев — [карточки](00_INDEX.md) с уникальным ID, путём теста, fixture, действием и ожидаемым результатом. Для карточек с дополнительными материалами тестовая модель использует [локальные входы и регрессии](05_REFERENCE_IMPLEMENTATIONS.md). Подготовленный тест проверяется на исходном кандидате для наблюдения требуемого изменения и на кандидате с правкой. Для новых адаптеров отсутствие объявленного публичного входа считается ожидаемым красным результатом до реализации. Ошибка окружения фиксируется как блокировка.

## Стенд и данные

| Fixture | Подготовка и наблюдение |
|---|---|
| `clock` | Контролируемые монотонные и wall-clock шкалы с независимым сдвигом. Deadline без реального сна. Проверки на границе TTL и пересечении рестарта. |
| `two_projects` | Временные корни A и B, фиксированные ID, две вкладки, отдельные базы. Читаем строки напрямую после публичного запроса только для проверки атомарности. |
| `git_fixture` | Локальные коммиты A/B, изменённый index и контролируемый sentinel. Использовать только собственный временный репозиторий. До и после сохранять OID refs, index hash и хэши файлов. |
| `graph_fixture` | Линейная цепь, ромб, цикл, unknown ID, 5000 узлов, 4 attempts, несколько конфликтующих путей. Генерировать с фиксированным seed. |
| `wire_fixture` | Кадры JSON-RPC и PTY, Unicode и ANSI, неизвестный тип, чужой ресурс, записанные события четырёх CLI. Живой PTY использует локальный helper. |
| `provider_fixture` | Локальный fake HTTP с 200/403/429/timeout, job store, искусственные секреты и повторная доставка. Любой внешний запрос в CI считается ошибкой стенда. |
| `ui_fixture` | Browser с фиксированным viewport, keyboard/focus, fake clock, synthetic snapshots. e2e переключает локальный демон с фикстурой и перезапускает WS. |
| `migration_fixture` | Пустая база и отдельный снимок каждой предыдущей ревизии с минимальными строками. Проверить schema_version, сохранность данных, STRICT/FK, повторный запуск и ошибку в середине миграции. |

Python тесты карточек вызываются из `aconsole_prototype/` через `python -m pytest tests/acceptance/<gate>/test_<id>.py -q`. TypeScript тесты лежат в `src/presentation/client/tests/<gate>/<ID>.test.ts` и вызываются из каталога клиента через `npm run test -- tests/<gate>/<ID>.test.ts`. Команды и fixture ниже являются спецификацией для будущей тестовой модели. Gate runner собирает результаты этих путей и сквозных сценариев.

Каждый тест должен завершать созданные процессы, освобождать порты и временные каталоги. Для гонки использовать барьер конкурентных задач. Для тайм-аутов использовать fake clock, кроме настоящего process/WS smoke. Негативная ветка проверяет код ошибки и отсутствие побочного эффекта. Сквозной отчёт содержит OID/tree hash, окружение, команды, число тестов, ошибки и артефакты. Упавший или пропущенный обязательный сценарий держит ворота открытыми.

## G0

Запустить базовые ограничения и сценарий `test_g0_baseline`. Использовать образец с мёртвым RPC и ребром к неизвестному ID. Мёртвый метод отклоняется по реестру, error envelope содержит стабильный код, граф не сохранён. Ruff, typing, import-linter, no-JS, raw SQL и ограничения классов проходят.

```bash
bash scripts/ci.sh
python -m pytest tests/release/test_g0_baseline.py -q
```

## G1

`test_g1_kernel` импортирует приложение с отключённым GIL, регистрирует loaded resources E0, выполняет JSON roundtrip всех типов ошибок и проверяет существующие переходы пяти агрегатов. После запуска до выбора проекта нет state writer, PTY или диагностического процесса. Генератор контрактов при повторе даёт прежний результат.

```bash
python -m pytest tests/unit tests/release/test_g1_kernel.py -q
```

## G2

`test_g2_persistence` пробует открыть чистые settings верным и неверным ключом, поднимает две state базы, выполняет миграции из предыдущих снимков, отменяет ожидающую writer coroutine, закрывает A и читает B. Повтор telemetry event даёт один агрегат, tmpfs держит лимит, настройки недоступны обычному SQLite.

```bash
python -m pytest tests/acceptance/g2 tests/release/test_g2_persistence.py -q
```

## G3

`test_g3_protocols` подключает два локальных клиента, сверяет ID ответа и тип ошибки, провоцирует переполнение event ring и запрещённый Origin. Списки MCP сверяются для всех режимов. Hook PermissionRequest проходит allow, deny, release и timeout, а чужой токен не даёт прочитать или завершить запрос. Повторить с двумя HTTP-ожиданиями, отменой одного и отключением последнего клиента. При ошибке bind и завершении до readiness WS продолжает работу, новые вкладки видят причину, обязательный hook-профиль блокируется.

```bash
python -m pytest tests/acceptance/g3 tests/release/test_g3_protocols.py -q
```

## G4

`test_g4_execution` использует временный Git. Запуск с незаявленным mount отклоняется, shadow checkpoint сохраняет staged/unstaged данные отдельно, stale integration отклоняется, проверка фиксирует указанный OID. Два конкурентных consume дают один эффект. Прогон допускает только выделенную локальную среду теста.

```bash
python -m pytest tests/acceptance/g4 tests/release/test_g4_execution.py -q
```

## G5

`test_g5_research` создаёт slug, импортирует результат с источниками, повторяет одинаковый запрос, меняет expected revision и подаёт 403 от fake HTTP. Ожидаются уникальные ревизии, точный cache hit, отказ CAS и action_required. Переключение L2-профиля по квоте сохраняет историю сообщений и опубликованный курсор, fake provider не получает fixture-секрет.

```bash
python -m pytest tests/acceptance/g5 tests/release/test_g5_research.py -q
```

## G6

`test_g6_orchestration` замораживает план с ромбом, сопоставляет Kahn-слои, запускает два claim одного L1 и два пересекающихся scopes. Проверяет просроченный fence и restart. Один узел восстанавливается accepted с отчётом, другой superseded с перенесёнными рёбрами. Третье расширение при baseline 10 отклоняется. Добавить сбой второй вставки графа, последующий идемпотентный повтор и проверку постоянства ID после перезапуска.

```bash
python -m pytest tests/acceptance/g6 tests/release/test_g6_orchestration.py -q
```

## G7

`test_g7_context` создаёт 4 языка, индексирует скан, меняет тело, затем сигнатуру Python. Измеряет оба хэша, скелет соседа, 3-hop срез и все байтовые лимиты с Unicode. Подтверждённый prefix повторно опускается только для связанного провайдера/сессии.

```bash
python -m pytest tests/acceptance/g7 tests/release/test_g7_context.py -q
```

## G8

`test_g8_quality` запускает Gate Blast на фиксированном OID. Исключённый артефакт не инвалидирует receipt, правка исходника и версия инструментов инвалидируют. Проверяются статусы job, локальный CI и provenance результатов четырёх анализаторов. Сохранение Canvas стабильно, две конкурирующие правки заметки дают конфликт. Для lookup выполнить 1000 прогретых повторов на релизной машине и приложить p50/p95 отдельно от Git-хэша; целевой p50 ≤0,1 мс.

```bash
python -m pytest tests/acceptance/g8 tests/release/test_g8_quality.py -q
```

## G9

`test_g9_pty` в Linux запускает helper, сравнивает двоичные байты и геометрию, проверяет split Unicode, ограничение 2 МиБ, 32 КиБ и 16 мс fake clock. После разрыва клиента процесс работает, после stop собран. Повторить адаптеры по четырём локальным фикстурам, включая неполную JSONL-строку и ротацию Codex, дочернее согласование OpenCode и нативный Cursor, затем выполнить live smoke с каждым настроенным CLI, приложить версии.

```bash
python -m pytest tests/acceptance/g9 tests/release/test_g9_pty.py -q
```

## G10

`test_release_smoke` устанавливает wheel и раздаёт собранный клиент. Путь пользователя: проект → сессия → PTY/Stream → approval → freeze → claim → L2 → Gate Blast → принятие → checkpoint diff → reconnect → stop. Проверить все пять экранов, клавиатуру, 500 мс и смену approval, сохранение фокуса/геометрии, устаревший snapshot cursor, PNG, release ресурсов. Лог содержит tree/build ID и результаты G0–G9 на этом же кандидате.

```bash
bash scripts/ci.sh
bash scripts/build.sh
python -m pytest tests/acceptance tests/release -q
cd src/presentation/client
npm run test
npm run test:e2e
```
