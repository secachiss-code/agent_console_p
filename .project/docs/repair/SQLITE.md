# SQLite и подтверждение среды

Пути к реализации даны от `aconsole_prototype/`. Тестовые пути также относятся к этому каталогу. Каркас файлов дополняется импортами показанных типов и используемыми константами текущего модуля. Для конфликтующих изменений одного файла порядок указан в [реестре](README.md#реестр-l1).

## R01

**Проверить доставку результата из другого потока.** Связь с D11, D12 и S05. Цель — `scripts/probe_asyncio.py`. Выход — отчёт по конкретному Python, режиму GIL, селектору и разрешениям среды.

Запускать каждую проверку в отдельном процессе. Родитель задаёт внешний watchdog 5 с. В дочернем процессе разрешены метки фаз, но у ожидающего future отсутствует внутренний таймер, который сам пробудил бы цикл. Снять `sys.version`, `sys.executable`, `Py_GIL_DISABLED`, `sys._is_gil_enabled()`, имя селектора и результат `socketpair.send` с errno. Снять признак GIL повторно в процессе с SQLCipher. Режим `PYTHON_GIL=1` запускать с начала процесса. Для драйвера, который при импорте включает GIL, принудительный режим GIL-off не входит в матрицу приёмки SQLCipher.

```python
from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from threading import Event, Thread


def socket_probe() -> None:
    reader, writer = socket.socketpair()
    with reader, writer:
        reader.settimeout(1.0)
        if writer.send(b"x") != 1 or reader.recv(1) != b"x":
            raise RuntimeError("socketpair did not deliver byte")


async def callback_probe() -> None:
    loop = asyncio.get_running_loop()
    future: asyncio.Future[int] = loop.create_future()
    armed = Event()

    def work() -> None:
        if armed.wait(2.0):
            _ = loop.call_soon_threadsafe(future.set_result, 42)
            print("scheduled", flush=True)

    worker = Thread(target=work, daemon=True)
    worker.start()
    _ = loop.call_soon(armed.set)
    value = await future
    if value != 42:
        raise RuntimeError("unexpected callback result")
    worker.join(1.0)


async def executor_probe() -> None:
    def work() -> int:
        print("executor-finished", flush=True)
        return 42

    if await asyncio.to_thread(work) != 42:
        raise RuntimeError("unexpected executor result")


type Probe = Callable[[], None]
```

CLI принимает `socket`, `callback`, `executor` и вызывает одну проверку. Сначала сравнить ограниченную и разрешённую среды, затем менять версии Python или loop factory только если в разрешённой среде сбой сохраняется. Привязка результата к среде обязательна.

**Контракт теста** — `tests/unit/core/test_asyncio_probe.py`. На разрешённом runner три exit 0. Изолированная fixture возвращает `EPERM` через подмену socket-порта и проверяет выход с категорией «среда». Зависшая fixture прекращается внешним watchdog и сохраняет последнюю метку. У реального EPERM записать отдельно фазу `send`; тайм-аут callback сам по себе не локализует сбой.

## R02

**Ввести предварительную проверку среды CI.** Связь с D11, D12, S05 и I18. Цель — `scripts/ci.sh`. Использовать тот же Python, которым дальше вызывается pytest. В профиле запустить R01 и при его отказе завершить прогон с причиной `ENV_UNQUALIFIED`. В локальной песочнице при EPERM выводить тот же результат. В релизном прогоне использовать штатный runner, где локальный wakeup разрешён. Оставить поддержку заявленного CPython 3.15t, отдельно обозначить факт включения GIL для SQLCipher.

```bash
run_asyncio_preflight() {
    local phase
    for phase in socket callback executor; do
        if ! timeout -k 1s 5s "$PY" -u scripts/probe_asyncio.py "$phase"; then
            printf 'ENV_UNQUALIFIED asyncio phase=%s\n' "$phase" >&2
            return 1
        fi
    done
}
```

`PY` — уже объявленный путь основного интерпретатора сценария. Вызвать preflight через текущий `run` до pytest. В D11, D12 и S05 оставить штатное ожидание и добавить ограничение процесса в сценариях приёмки. По результату R01 предварительное решение — проверка среды без замены event loop. При расхождении сначала прикладывать новый отчёт R01, потом выбирать изменение runtime.

**Контракт теста** — `tests/release/test_asyncio_preflight.py`. Stub процесс возвращает ошибку на `socket`, аргументы сохраняют выбранный интерпретатор, pytest не вызван. Исправный runner достигает pytest. Самопроизвольное включение GIL при сборе параллельных тестов даёт явную диагностику профиля.

## D04

**Разделить фабрики соединений проекта по назначению.** Цель — `src/infrastructure/persistence/project_connection.py`. Путь отсутствует в текущем дереве, D11 и D13 получают фабрики через `connect`. Writer открывает SQLite с проверкой потока, writer и миграция проекта согласуют WAL. Reader открывается после миграции, в `mode=ro`, с передачей между нитями исключительно под арендой и только на сборке SQLite с `threadsafety == 3`.

```python
import sqlite3
from contextlib import closing
from pathlib import Path


def configure(connection: sqlite3.Connection) -> None:
    with closing(connection.execute("PRAGMA foreign_keys = ON")):
        pass


def open_project_writer(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    try:
        configure(connection)
        with closing(connection.execute("PRAGMA journal_mode = WAL")) as cursor:
            row: object = cursor.fetchone()
        if row != ("wal",):
            raise RuntimeError("project requires WAL")
    except BaseException:
        connection.close()
        raise
    return connection


def open_project_reader(path: Path) -> sqlite3.Connection:
    if sqlite3.threadsafety != 3:
        raise RuntimeError("read pool requires serialized SQLite")
    uri = path.resolve(strict=True).as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
    try:
        configure(connection)
    except BaseException:
        connection.close()
        raise
    return connection
```

Существующие миграции сохраняют свой engine, D15 передаёт две разные фабрики. R07 дополнительно включает и проверяет `query_only`. На read connection авторитетная граница записи — сам `mode=ro`.

**Контракт теста** — `tests/acceptance/g2/test_d04.py`. Создать две writable связи, каждая сообщает WAL/FK и отклоняет неверный FK. Reader открывает существующий файл, чтение работает, изменение и создание отсутствующего файла отклонены.

## R03

**Завершать writer при отказе его соединения.** Связь с D11. Цель — `src/infrastructure/persistence/sqlite_writer_thread.py`. Старт сохраняет existing API `start() -> None`. Создание, установка режима, использование и закрытие происходят в worker. Ошибка открытия или настройки прекращает контур, публикует ошибку уже принятым задачам и запрещает новые, а `close` видит завершившийся поток. Внутренний тип состояния — `Literal["new", "running", "draining", "failed", "closed"]`. Все переходы под `_gate`.

```python
def _fail_worker(self, error: BaseException) -> None:
    with self._gate:
        self._state = "failed"
        self._queue.shutdown(immediate=False)
        self._stopped_accepting.set()
    while True:
        try:
            pending = self._queue.get_nowait()
        except ShutDown:
            return
        try:
            pending.fail(error)
        finally:
            self._queue.task_done()


def _serve(self) -> None:
    try:
        connection = self._connect(self._path)
        try:
            connection.isolation_level = None
            self._consume(connection)
        finally:
            connection.close()
    except BaseException as error:
        self._fail_worker(error)
    finally:
        self._note("worker closed")
```

Обновить ветки `start/submit/close` под новый enum состояния в этом файле, сохранив текущую модель дренажа до R06. В `_consume` каждый успешный `get` имеет `task_done` в finally, включая ошибку. При ошибке `thread.start()` откатить ссылку и состояние до публикации. На фатальном закрытии сохранить исходную ошибку для агрегированного сообщения, если close также выбрасывает исключение. Обычные исключения отдельной операции обрабатывает R04.

**Контракт теста** — расширение `tests/acceptance/g2/test_d11.py`. Управляемая фабрика сначала ждёт барьер, затем падает. Принятые до ошибки получают terminal failure, новые отклонены, поток завершается. Второй сценарий ломает настройку после открытия, проверяет один close на том же thread ID.

## R04

**Откатывать неудачную заявку writer.** Связь с D11. Цель — `src/infrastructure/persistence/sqlite_writer_thread.py`. Операция получает connection только на время своего синхронного callback. Контракт операции запрещает менять границы транзакции, выполнять внешнее I/O и возвращать cursor/connection. Использовать существующие `_Job` и `WriterEvent`.

```python
def _transaction(self, connection: sqlite3.Connection, job: _Job) -> None:
    try:
        _ = connection.execute("BEGIN IMMEDIATE")
        job.run(connection)
        _ = connection.execute("COMMIT")
    except BaseException as error:
        try:
            if connection.in_transaction:
                _ = connection.execute("ROLLBACK")
        except sqlite3.Error as rollback_error:
            job.fail(error)
            raise RuntimeError("writer rollback failed") from rollback_error
        if not isinstance(error, Exception):
            job.fail(RuntimeError("writer operation aborted"))
            raise
        job.fail(error)
        return
    self._note("commit")
    job.succeed()
```

При ошибке rollback R03 закрывает повреждённое соединение и завершает очередь ошибкой. Успех доступен только после commit. Для `BEGIN` busy транзакция может отсутствовать, следом worker принимает следующую команду. Зафиксировать сообщения для late submit после фатального отказа без SQL/значений.

**Контракт теста** — `tests/acceptance/g2/test_d11.py`. Сохранить проверку исходного исключения, нулевого остатка после rollback и FIFO. Добавить отказ begin/commit, отказ rollback и проверку, что после отказа rollback следующий callback не вызван. Открытие, использование и закрытие имеют один thread ID.

## R05

**Подключить типизированную доставку исхода заявки.** Связь с D11/D12 и R01. Цель — `src/infrastructure/persistence/sqlite_writer_thread.py`. Переключить существующий submit на R38. Сигнатура `submit[T](operation: Callable[[sqlite3.Connection], T]) -> asyncio.Future[T]` остаётся синхронной. Замыкания текущего `_Job` несут loop и конкретный future. Предыдущие outcome classes, алиас и функции из этого файла удаляются, что освобождает место под R06.

```python
def succeed() -> None:
    schedule_outcome(loop, future, Done(held[0]))


def fail(error: BaseException) -> None:
    schedule_outcome(loop, future, Failed(error))
```

Один `_Job` обрабатывается один раз. Ветки успеха и ошибки взаимоисключающие. Штатный shutdown закрывает loop после R06 и завершения waiters. Если кому-то нужен `deliver_if_pending` из старого пути импорта, сохранить осмысленный реэкспорт нового API.

**Контракт теста** — `tests/acceptance/g2/test_d11.py` и `test_d12.py`. Проверить значение/исключение и callback на правильном loop. Отмена future до commit не приводит к InvalidStateError. Закрытый loop одного клиента не препятствует следующей заявке.

## R38

**Доставлять исход writer на владеющем loop.** Связь с D11/D12 и R01. Цель — `src/infrastructure/persistence/sqlite_writer_outcome.py`. Пакет хранит результат и loop конкретной заявки. Worker планирует callback, который единственный читает и завершает future. Отмена ожидания влияет только на future.

```python
@dataclass(frozen=True, slots=True)
class _Done[T]:
    value: T


@dataclass(frozen=True, slots=True)
class _Failed:
    error: BaseException


Done = _Done
Failed = _Failed
type Outcome[T] = _Done[T] | _Failed


def deliver_if_pending[T](future: asyncio.Future[T], outcome: Outcome[T]) -> None:
    if future.done():
        return
    if isinstance(outcome, _Failed):
        future.set_exception(_future_error(outcome.error))
    else:
        future.set_result(outcome.value)


def schedule_outcome[T](
    loop: asyncio.AbstractEventLoop,
    future: asyncio.Future[T],
    outcome: Outcome[T],
) -> None:
    try:
        _ = loop.call_soon_threadsafe(deliver_if_pending, future, outcome)
    except RuntimeError:
        if not loop.is_closed():
            raise
        _LOGGER.warning("writer outcome abandoned after loop close")
```

Функция `_future_error(cause: BaseException) -> Exception` возвращает обычное исключение, кроме `StopIteration`. Для `StopIteration`, `SystemExit` и других нештатных исходов создаёт `RuntimeError("writer operation aborted")`. Это избегает ошибки `Future.set_exception` на `StopIteration` и не переносит управляющий сигнал в чужой loop.

Закрытый loop означает потерю доставки в покинутый клиентский контур. Commit остаётся в базе. Счётчик или сообщение предупреждения ограничивается безопасным фиксированным текстом.

**Контракт теста** — `tests/unit/persistence/test_sqlite_writer_outcome.py`. Успех, ошибка, StopIteration, отменённый future и закрытый loop. Годный runner подтверждает callback на нужной нити. Исчезнувший loop приводит к одной безопасной записи в лог и не препятствует доставке результата в живой loop.

## R06

**Дренировать writer при закрытии.** Связь с D12 и будущим владельцем D15. Цель — `src/infrastructure/persistence/sqlite_writer_thread.py`. Сохранить `close()` для синхронных владельцев, добавить `aclose()`. Stop и enqueue линейризуются общим lock. Каждый конкурентный close ждёт тот же worker. Таймаут ожидания сообщает незавершённость и сохраняет handle, повторное ожидание допустимо.

```python
def close(self, *, timeout: float | None = None) -> None:
    with self._gate:
        worker = self._thread
        if worker is threading.current_thread():
            raise RuntimeError("writer cannot join itself")
        if self._state in {"new", "running"}:
            self._state = "closed" if worker is None else "draining"
            self._queue.shutdown(immediate=False)
            self._stopped_accepting.set()
    if worker is None:
        return
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError("writer is still draining")
    with self._gate:
        if self._state == "draining":
            self._state = "closed"


async def aclose(self, *, timeout: float = 5.0) -> None:
    await asyncio.to_thread(self.close, timeout=timeout)
```

Ограничение R06 — callback приложения может блокировать рабочую нить произвольно долго. В этом случае экземпляр остаётся в `draining`; E1 возвращает явную ошибку завершения и удерживает экземпляр, пока нить жива. Повторный close следует той же ветке. Синхронный `close()` без аргумента сохраняет текущее ожидание; production lifecycle вызывает ограниченный `aclose`.

**Контракт теста** — `tests/acceptance/g2/test_d12.py`. Барьерами удержать первую запись, принять вторую, отменить первый future, одновременно закрыть с двух нитей и попытаться отправить третью. Две строки в порядке FIFO, третья не принята, `aclose` позволяет loop выполнить heartbeat, обе нити и соединение завершились. Отдельно очередь из 128 ожидающих заявок, немедленный отказ 129-й и таймаут join с повторным успешным закрытием.

## R07

**Пробудить ожидающих read pool при закрытии.** Связь с D13. Цель — `src/infrastructure/persistence/sqlite_read_pool.py`. Заменить очередь и отдельный lock на `Condition` с deque. `_opened` включает зарезервированные открытия, активные и idle-соединения. В момент закрытия под lock сбрасываются idle и `notify_all`. Ветви закрытия физического ресурса выполняются вне lock. После ошибки открытия освобождается reservation, после ошибки rollback соединение выбрасывается. Новый checkout проверяет состояние заново после любого пробуждения.

```python
def _acquire(self) -> sqlite3.Connection:
    with self._condition:
        while True:
            if self._closed:
                raise RuntimeError("read pool is closed")
            if self._idle:
                return self._idle.popleft()
            if self._opened < self._size:
                self._opened += 1
                break
            self._condition.wait()
    try:
        connection = self._open()
    except BaseException:
        self._drop_slot()
        raise
    with self._condition:
        if not self._closed:
            return connection
    self._discard(connection)
    raise RuntimeError("read pool is closed")


def close(self) -> None:
    with self._condition:
        if self._closed:
            return
        self._closed = True
        idle = tuple(self._idle)
        self._idle.clear()
        self._condition.notify_all()
    for connection in idle:
        self._discard(connection)


def _release(self, connection: sqlite3.Connection) -> None:
    try:
        if connection.in_transaction:
            connection.rollback()
        _enable_query_only(connection)
    except sqlite3.Error:
        self._discard(connection)
        return
    except BaseException:
        self._discard(connection)
        raise
    with self._condition:
        if not self._closed:
            self._idle.append(connection)
            self._condition.notify()
            return
    self._discard(connection)


def _discard(self, connection: sqlite3.Connection) -> None:
    try:
        _close_quietly(connection)
    finally:
        self._drop_slot()


def _drop_slot(self) -> None:
    with self._condition:
        self._opened -= 1
        self._condition.notify()
```

`_idle: deque[sqlite3.Connection]`, `_condition: threading.Condition`. Каждый выход из `connection()` закрывает аренду через `finally`. Нельзя отдавать живой cursor или connection за пределы блока. Закрытие пула неблокирующее относительно занятых арендаторов, активное соединение закрывается на возврате. Гонка open/close линейризуется на второй проверке `_closed`. Idle connection может перейти другой нити, поэтому production D15 принимает только read factory D04.

**Контракт теста** — `tests/acceptance/g2/test_d13.py`. При размере 1 удерживать аренду, достоверно дождаться входа второго потока в `Condition.wait` через test instrumentation, закрыть пул и проверить, что поток уже получил отказ до возврата аренды. При возврате — ровно один физический close. Добавить гонку после резервирования до открытия, открытие с отказом, несколько waiters, возврат после ошибки SQL, повторное чтение и отказ записи.

## R08

**Объявить системный keyring зависимостью.** Связь с D01. Цель — `pyproject.toml`. Добавить `"keyring"` в `[project].dependencies`, поскольку получение ключа относится к settings/E0. Проверить метаданные wheel, typed import и управляемого Linux runner с работающим backend. Если пакет не поставляет типы, граница импорта ограничивается минимальным stub для `get_password(service_name: str, username: str) -> str | None` в `typings/keyring/__init__.pyi` отдельной карточкой по правилу одного файла. Её ввести только после проверки выбранной версии. Fake backend в обычном CI вводится через параметр D01.

**Контракт теста** — `tests/release/test_settings_key_dependency.py`. У wheel есть Requires-Dist для keyring, импорт в установленной среде проходит, обычный запуск unit тестов не требует разблокированного пользовательского хранилища.

## D01

**Получить ключ settings из keyring.** Цель — `src/infrastructure/persistence/settings_key.py`. Использовать фиксированные `aconsole/settings-db`. Отсутствующий, пустой или содержащий NUL ключ отклонять до SQLCipher. При ошибке backend вывести константное сообщение без исходного исключения. Ключ передаётся только аргументом владельцу settings.

```python
from collections.abc import Callable

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type ReadPassword = Callable[[str, str], str | None]


def load_settings_key(read: ReadPassword | None = None) -> str:
    if read is None:
        from keyring import get_password

        read = get_password
    try:
        key = read("aconsole", "settings-db")
    except Exception:
        raise AconsoleError(
            code=ErrorCode.POLICY_UNSUPPORTED,
            category=ErrorCategory.INFRA,
            message="Settings keyring is unavailable",
        ) from None
    if not key or "\x00" in key:
        raise AconsoleError(
            code=ErrorCode.INVALID_PARAMS,
            category=ErrorCategory.VALIDATION,
            message="Settings database key is missing or invalid",
        )
    return key
```

Не изменять `open_settings_connection(path, key, *, connect=...)`, поскольку он используется тестами D02 и миграцией. Путь keyring → миграция → usable connection появляется в R26.

**Контракт теста** — `tests/acceptance/g2/test_d01.py`. Fake получает точно два ожидаемых идентификатора, проверяются отсутствие записи, пустое значение, NUL и заблокированное хранилище. Ошибка backend с искусственным секретом не выводит его. На публичном входе R26 при ошибке файл и sidecars отсутствуют.

## R09

**Сериализовать вход в Alembic внутри процесса.** Связь с D03 и state migrations. Цель — `src/infrastructure/persistence/migrations/alembic_gate.py`. Общее ограничение относится к модульной прокси `alembic.context`: критическая секция покрывает весь `command.upgrade` и выбор config. Lock один для обеих цепочек и всех путей. Он не защищает от многопроцессности, SQLite отдельно сериализует запись. Синхронный вход вызывается вне loop, если lifecycle асинхронный.

```python
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Lock

_gate = Lock()


@contextmanager
def serialized_alembic() -> Iterator[None]:
    with _gate:
        yield
```

Сопоставить stack trace R30 с установленной реализацией `alembic.context`. Перед исправлением D03 записать безопасные `invocation_id`, `id(config)`, ожидаемый и фактический thread ID на входе upgrade/env. Удалить диагностическую вставку после подтверждения. Вложенный вызов upgrade из Alembic revision запрещён контрактом.

**Контракт теста** — `tests/unit/persistence/test_alembic_gate.py`. Две цепочки и два пути входа через барьеры, максимум один активный вызов, исключение первого выпускает второго. Результат сохраняется отдельно от integration D03.

## R10

**Запускать settings upgrade под общей блокировкой.** Связь с D03. Цель — `src/infrastructure/persistence/migrations/settings/upgrade.py`. Режим DB-API проверяет thread affinity по умолчанию. Создание raw connection, config, выполнение Alembic и завершение — один синхронный вызов под R09.

```python
def upgrade(db_path: Path, key: str, revision: str = "head") -> None:
    from alembic import command

    with serialized_alembic():
        connection = open_settings_connection(db_path.resolve(), key)
        try:
            config = _config()
            config.attributes["connection"] = connection
            command.upgrade(config, revision)
        finally:
            _close_quietly(connection)
```

Закрытие в `finally` также покрывает ошибку построения config. R12 добавит транзакцию. R26 перенесёт создание соединения из этого участка в SQLAlchemy creator по совместимому промежуточному контракту R12.

**Контракт теста** — `tests/acceptance/g2/test_d03.py`. Запустить два независимых `upgrade` к разным файлам и два к одному новому файлу. `--parallel-threads=2 --iterations=20` отдельно в режиме GIL-on. После ожидания пять STRICT-таблиц в каждом файле и своя revision row. Дополнить штатный тест сохранения данных.

## R11

**Запускать state upgrade под той же блокировкой.** Связь с D05–D10 и D24. Цель — `src/infrastructure/persistence/migrations/state/upgrade.py`. Оставить независимую сериализацию проектного открытия D24. Вход в Alembic синхронный, путь и revision передаются полностью.

```python
def upgrade(db_path: Path, revision: str = "head") -> None:
    from alembic import command

    with serialized_alembic():
        command.upgrade(_config(db_path), revision)
```

**Контракт теста** — `tests/acceptance/g2/test_d03.py` и `test_d24.py`. Одновременно запустить settings и state к разным каталогам, проверить таблицы и конфиг целевой цепочки. При отказе state следующая миграция settings всё равно завершается. Повтор штатных D06–D08 проверяет сохранность ранее мигрированных строк.

## R12

**Сделать миграцию settings транзакционной.** Связь с D03. Цель — `src/infrastructure/persistence/migrations/settings/env.py`. Использовать SQLAlchemy connection и явный `BEGIN IMMEDIATE` перед настройкой migration context. Alembic видит внешнюю транзакцию и работает внутри неё. Ревизия, таблицы и данные фиксируются вместе. `context.is_offline_mode()` остаётся ошибкой. Переходный вход принимает либо старый raw connection, либо новую фабрику. Финальный вход фабрики используется R26.

```python
type SettingsCreator = Callable[[], sqlcipher3.Connection]


def run_migrations_online() -> None:
    creator = _get_creator(context.config)
    engine = create_engine(
        "sqlite://", module=sqlcipher3, creator=creator, poolclass=pool.NullPool,
    )
    try:
        with engine.connect() as connection, connection.begin():
            _ = connection.exec_driver_sql("BEGIN IMMEDIATE")
            context.configure(connection=connection, transactional_ddl=True)
            context.run_migrations()
    finally:
        engine.dispose()
```

`_get_creator(config: Config) -> SettingsCreator` читает `connection_factory` из attributes как внутренний параметр, сужает тип callback границей `callable` и проверяет возвращённый DB-API класс после вызова. Для промежуточного raw входа допускается текущий `_reuse` с защитным close в upgrade. Финальная версия фабрики позволяет NullPool управлять единственным физическим close. В тестах проверить фактический BEGIN и отсутствие частичной схемы при сбое DDL. Сохранить поведение повторного upgrade на установленной `0001`.

**Контракт теста** — `tests/acceptance/g2/test_d03.py`. Тестовая цепочка выбрасывает исключение после первого DDL и перед фиксацией revision. Повторное открытие правильным ключом показывает прежнюю схему и версию, retry проходит. Неправильный ключ и plain SQLite отклонены. [Контракт Alembic об общей транзакции](https://alembic.sqlalchemy.org/en/latest/cookbook.html#sharing-a-connection-across-one-or-more-programmatic-migration-commands)

## R26

**Открыть мигрированные settings по ключу из хранилища.** Связь с D01–D03 и D23. Цель — `src/infrastructure/persistence/migrations/settings/upgrade.py`. Внутри `upgrade` передать поздний creator из R12, который возвращает `sqlcipher3.Connection` либо закрывает неожиданный объект. Снаружи добавить контекстный менеджер, который применяет миграцию и открывает продуктовый settings connection на той же нити. Сборка settings в E0 вызывает этот менеджер в владельце ресурса, а registry получает только уже открытое соединение.

```python
def upgrade(db_path: Path, key: str, revision: str = "head") -> None:
    from alembic import command

    target = db_path.resolve()

    def connect() -> sqlcipher3.Connection:
        raw = open_settings_connection(target, key)
        if not isinstance(raw, sqlcipher3.Connection):
            raw.close()
            raise RuntimeError("settings migration requires SQLCipher")
        return raw

    with serialized_alembic():
        config = _config()
        config.attributes["connection_factory"] = connect
        command.upgrade(config, revision)


@contextmanager
def migrated_settings(
    path: Path, *, read_password: ReadPassword | None = None,
) -> Iterator[sqlite3.Connection]:
    key = load_settings_key(read_password)
    upgrade(path, key)
    with closing(open_settings_connection(path, key)) as connection:
        yield connection
```

У контекста один владелец нити. Асинхронный вызывающий код выносит весь блок вместе с работой repository на владеющую нить. В приложении с постоянно открытой нитевой связью она создаётся, используется и закрывается только владельцем. Текущий E0 лишь сообщает число загруженных модулей; при реализации B01 подключить `migrated_settings` к реальному старту до выдачи дескриптора и не замыкать граф на весь B01. R31 удаляет переходный raw вход после проверки всех вызовов.

**Контракт теста** — `tests/acceptance/g2/test_d01.py` и `test_d03.py`. Fake keyring, корректное открытие и чтение registry через менеджер, исключение тела закрывает connection, отсутствующий ключ оставляет путь отсутствующим. Отдельно считать thread ID на open/use/close и проверить единственность каждого физического close.

## R31

**Удалить переходный вход сырого соединения Alembic.** Связь с D03. Цель — `src/infrastructure/persistence/migrations/settings/env.py`. После R26 использовать только creator. Из `config.attributes` значение принимается как `object`, граница динамического вызова проверяет возвращённый класс. Код внутри Alembic получает строгий `SettingsCreator`.

```python
def _get_creator(config: Config) -> SettingsCreator:
    entry: object = config.attributes.get("connection_factory")
    if not callable(entry):
        _fail("settings migration requires the SQLCipher connection factory")
    def create() -> object:
        result: object = entry()
        return result

    return _checked_creator(create)


def _checked_creator(create: Callable[[], object]) -> SettingsCreator:
    def connect() -> sqlcipher3.Connection:
        raw = create()
        if not isinstance(raw, sqlcipher3.Connection):
            _fail("settings migration requires SQLCipher")
        return raw

    return connect
```

**Контракт теста** — `tests/acceptance/g2/test_d03.py`. Подать config с прямым DB-API connection и config с неверной фабрикой. Ошибка появляется до первого DDL. Production creator завершает D03 и mixed D03/state матрицу.

## R35

**Выделить поддерживаемый SQLCipher-прогон CI.** Связь с D02, D03, D23 и новой интеграцией D01. Цель — `scripts/ci.sh`. Текущий CI безусловно задаёт `PYTHON_GIL=0`. Установленная SQLCipher extension при штатном импорте включает GIL. Для неё нужен отдельный процесс с GIL-on с самого запуска. Остальные тесты продолжают проходить с GIL-off. Исключить файлы SQLCipher до импорта, потому что `pytest -m` или `-k` могут фильтровать уже после collection.

```bash
settings_tests=(
    tests/acceptance/g2/test_d01.py
    tests/acceptance/g2/test_d02.py
    tests/acceptance/g2/test_d03.py
    tests/acceptance/g2/test_d23.py
)
settings_ignores=()
for settings_test in "${settings_tests[@]}"; do
    settings_ignores+=("--ignore=$settings_test")
done
run "pytest-free-threaded" env PYTHON_GIL=0 "$PY" -m pytest \
    --parallel-threads=auto "${settings_ignores[@]}"
run "pytest-sqlcipher-gil-on" env PYTHON_GIL=1 "$PY" -m pytest \
    --parallel-threads=2 --iterations=2 "${settings_tests[@]}"
```

Удалить безусловный глобальный экспорт, оставить явный GIL-off для baseline check `gil` и lane free-threaded. Через `--collect-only` сверять объединение node IDs с последовательным полным запуском в поддерживаемой среде. Использовать приватные подкаталоги на каждое конкурентное выполнение, кроме тестов, намеренно разделяющих однажды созданную БД. Общий файл создаётся координатором fixture и освобождается после всех участников. Новые тесты, импортирующие SQLCipher на collection, включаются в этот список при добавлении. Дольше гонку D03 повторяет R28.

**Контракт теста** — `tests/release/test_sqlcipher_lanes.py`. Проверить точные параметры процессов, у каждой lane правильный GIL ещё до collection, node IDs покрываются однократно. Миграционный тест явно выполняется в двух потоках в поддерживаемом процессе.
