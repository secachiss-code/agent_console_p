# Доказательства и приёмка

## R30

**Зафиксировать воспроизводимый снимок исходных сбоев.** Связь с D03, D11, D12, D13 и S05. Цель при исполнении — `evidence/repair-baseline.md` внутри `.project/docs/plan`. Снять один набор проб с одинаковыми бинарями в обеих средах. Записывать идентичность кандидата, результат пробы, exit code, фазу остановки и минимум данных для повторения. Для D03 нужны стек и связанные thread IDs. Для D13 нужен подтверждённо заблокированный waiter. Каждый сценарий идёт в ограниченном процессе.

| Проверка на снимке 2026-11-29 | Результат |
|---|---|
| Версия | CPython 3.15.1 free-threading build, Alembic 1.20.1, pytest 9.2.0. Штатный импорт установленной SQLCipher extension включает GIL. |
| Ограниченная среда | `socketpair.send` возвращает `EPERM`. Callback с другой нити планировался, loop не обработал его до watchdog. Executor успевал закончить работу, результат не доставлялся. Вариант со внутренним таймером срабатывал и сам пробуждал loop, поэтому для контроля wakeup нужен внешний watchdog. |
| Те же локальные сокеты и asyncio вне песочницы | Байты socketpair доставлены, callback и executor вернули 42. |
| D11/D12/S05 в ограниченной среде | Exit 124 через 8 с для каждого writer теста и через 10 с для S05. У D11 writer ожидал следующую заявку, loop блокировался в selector. В D12 writer ждал barrier. У S05 executor был в ожидании новых задач, loop оставался в selector. |
| D11 + D12 + S05 вне песочницы | 7 тестов прошли за 0,41 с. Существующие проверки подтверждают нынешние сценарии в рабочей среде. Дополнительные регрессии writer и живая изоляция остаются задачами приёмки. |
| D03 одиночный | 1 тест прошёл. |
| D03 параллельный вне песочницы | `PYTHON_GIL=1`, два потока, две итерации. Ошибка в `SQLAlchemy set_regexp → dbapi_connection.create_function` на SQLCipher connection другого потока. В установленном Alembic `EnvironmentContext` выставляет `_proxy` и атрибуты через globals модуля `alembic.context`. В текущем коде `env.py` берёт connection через эту прокси. R09 проверяет точную передачу config двух пересекающихся вызовов. |
| D13 существующий | 1 тест прошёл. Проверяется возврат аренды после исключения. |
| D13 дополнительный | Инструментированный вход в queue.get подтверждён. Waiter остался заблокирован и после close, и после возврата занятого соединения. |
| Изоляция | Текущий инспектор сверяет предоставленный snapshot, PTY и CI используют обычный subprocess. В доступном PATH bubblewrap не обнаружен. Живой R17 требует runner из R36. |

Команды запускаются из `aconsole_prototype/`. `ACONSOLE_PY` указывает на абсолютный путь корневого `.venv/bin/python`.

```bash
timeout -k 2s 18s "$ACONSOLE_PY" -m pytest -p no:cacheprovider \
    tests/acceptance/g2/test_d11.py tests/acceptance/g2/test_d12.py \
    tests/acceptance/g4/test_s05.py --tb=short
PYTHON_GIL=1 timeout -k 2s 16s "$ACONSOLE_PY" -m pytest -p no:cacheprovider \
    tests/acceptance/g2/test_d03.py --parallel-threads=2 --iterations=2 --tb=short
```

Для D13 сохранить fixture с `threading.Event` для состояний `borrowed`, `waiting`, `completed`. Первый поток удерживает аренду, основной ожидает `waiting`, вызывает close и освобождает аренду. Выход baseline — `completed before return=False` и `completed after return=False`. После R07 оба значения True, waiter получает ошибку закрытого пула.

**Контракт проверки** — независимая модель повторяет команды и сверяет версии, exit codes, идентичность кандидата и фазу остановки. При расхождении фиксируются оба результата с привязкой к среде. Для D13 требуется подтверждённый вход в wait.

## R28

**Прогнать регрессии на одном кандидате.** Связь с G2/G3/G4/G5/G8/G9. Цель — `aconsole_prototype/scripts/repair_gate.py`. Запустить обязательные группы из приложения с внешними дедлайнами. Идентифицировать неизменяемый снимок Git tree/build id. Квалифицированный runner и Linux runner с готовым live runtime используют один кандидат. Отрицательную проверку unsupported и положительный live запуск фиксировать отдельно.

```python
from dataclasses import dataclass
from typing import Literal

type Gil = Literal["0", "1"]
type Lane = Literal["asyncio", "state", "settings", "wire", "runtime", "live"]


@dataclass(frozen=True, slots=True)
class GateCase:
    name: str
    lane: Lane
    argv: tuple[str, ...]
    timeout_s: float
    gil: Gil


@dataclass(frozen=True, slots=True)
class GateEvidence:
    candidate: str
    name: str
    elapsed_s: float
    exit_code: int | None
    timed_out: bool
    report: str
```

`run_case(case: GateCase, *, python: Path, root: Path, candidate: str) -> GateEvidence` вызывает абсолютный Python с нужным GIL. Использует отдельную процессную сессию, внешний watchdog, вывод с cap. На ошибке убирает дочернюю группу и ждёт reap. Общий exit 0 возможен, только когда все обязательные случаи завершены положительно. Пропущенный live testcase оставляет приёмку неполной. Запустить штатные lint, typecheck, tsc, import-linter, granularity и тесты CI через R35.

| Lane | Вход | Обязательный эффект |
|---|---|---|
| asyncio | R01, D11/D12/S05, внешний предел каждому процессу | Нет тайм-аутов здоровой среды. Результаты writer приходят после commit на правильном loop. S05 видит нужный OID. |
| state | D04, D06–D08, D11–D14, D24 | Схемы, FIFO/rollback, гонки close/return/open, явные тайм-ауты, ≤64 МиБ файлов кэша. |
| settings | D01–D03, D23. D03 повторяется в двух потоках 20 итераций, на двух путях и mixed settings/state | Правильная affinity, целостность схемы после ошибочной миграции, корректный ключ и шифрование. |
| wire | K03, P01, T01, T02 и R27 | Искусственные секреты отсутствуют в payload и диагностике. Python и TS fixtures согласованы. Дельты и ошибки используют нужные cursor/id. |
| runtime | R14–R17, R23–R25, R34, отрицательные fixtures PTY/I18/S05 | Нет dispatch без принятой политики. Cleanup при отмене, тайм-ауте и ошибке. |
| live | P03, I18, S05 в утверждённой Linux среде через реальные входы | Agent имеет RW своего worktree; Analysis и Verifier — RO. Все три имеют изолированную сеть и очищенное окружение. S05 подтверждает конкретный OID и удаляет отдельный checkout. |

**Контракт теста** — `tests/release/test_repair_gate.py`. Fake subprocess подтверждает отказ на timeout, ошибочном exit, отсутствующем live result, смешанных candidate IDs и неполном наборе. Живой результат проверяется по выводам тестов, версии candidate и runtime profile.

## R29

**Зарегистрировать подтверждённые переходы релизного DAG.** Связь с журналом и дашбордом. Цель — `.project/docs/plan/progress.jsonl`. После R28 сверить у каждой канонической карточки доказательство, исполнителей, кандидата и выполненные прямые зависимости. Для ещё заблокированных родителей оставить отчёт в evidence. Дописывать записи одним координатором в порядке DAG. После обновления выполнить render и check.

```python
from typing import Literal, NotRequired, TypedDict

type RecordedStatus = Literal["implementing", "implemented", "testing", "failed", "done"]


class ProgressEntry(TypedDict):
    id: str
    status: RecordedStatus
    role: Literal["implementation", "test"]
    model: str
    utc: str
    evidence: str
    candidate: NotRequired[str]
```

Для каждой карточки соблюдать `implementing → implemented → testing → done/failed`. Использовать разных исполнителей реализации и проверки по действующему генератору. Gate `implemented` записывается с candidate. Отчёт R28 покрывает пакет исправлений. Ворота G2/G3/G4/G5/G8/G9 получают done после всех своих L1 и штатного полного gate contract. G10 требует общего кандидата и G0–G9. R ID регистрируются в evidence этого дополнения. При переносе R ID в canonical TSV сначала проверить весь объединённый граф.

```bash
python3 .project/docs/plan/plan.py render
python3 .project/docs/plan/plan.py check
```

**Контракт теста** — `plan.py check` на новом состоянии и копия плана для отрицательных fixtures. Отказ при done без родителей, неверной роли, одинаковой модели, отсутствии candidate для gate, неизвестном vertex или устаревшем дашборде. Повторный render побайтно стабилен. Если live runner недоступен, evidence фиксирует конкретный blocker.
