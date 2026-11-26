# Базовые компоненты

Пути даны от `aconsole_prototype/`. За совместимость контракта отвечают существующие Python DTO, проверяемые wire fixtures и сгенерированные TypeScript-типы. Предшественники, потребители и порядок каждого ID указаны в [реестре](README.md#реестр-l1).

## R22

**Определить тип файловой системы фактического каталога кэша.** Связь с D14. Цель — `src/infrastructure/persistence/cache_filesystem.py`. На Linux открыть настроенный runtime directory с `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC`. Проверить владельца и режим, затем получить mount ID открытого дескриптора из `/proc/self/fdinfo`. По этому ID в `/proc/self/mountinfo` требуется ровно одна запись типа `tmpfs`. Путь по имени и наличие слова tmpfs в предке не доказывают тип фактической ФС.

```python
from pathlib import Path


def is_tmpfs(dir_fd: int) -> bool:
    try:
        fdinfo = Path(f"/proc/self/fdinfo/{dir_fd}").read_text(encoding="ascii")
        ids = [line.split()[1] for line in fdinfo.splitlines()
               if line.startswith("mnt_id:") and len(line.split()) == 2]
        if len(ids) != 1 or not ids[0].isdigit():
            return False
        mountinfo = Path("/proc/self/mountinfo").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return False
    candidates: list[str] = []
    for line in mountinfo.splitlines():
        head, sep, tail = line.partition(" - ")
        fields, fs = head.split(), tail.split()
        if sep and fields and fields[0] == ids[0] and fs:
            candidates.append(fs[0])
    return candidates == ["tmpfs"]
```

В режиме, где `/proc` отсутствует, включить промахи. D14 создаёт каталог через удерживаемый directory fd, затем сверяет mount ID нового fd тем же путём. Проверка режима родительского runtime dir допускает только приватный настроенный каталог, по умолчанию каталог пользователя внутри штатного runtime dir, с UID процесса и без записи группе/остальным.

**Контракт теста** — `tests/unit/persistence/test_cache_filesystem.py`. Открытые fd на tmpfs и обычной ФС, fixture с вложенным mount id другого типа, повреждённые и недоступные proc данные, отказ на symlink. Живой тест использует подготовленные каталоги runner, не монтирует ФС из теста.

## D14

**Открыть ограниченный кэш в tmpfs.** Цель — `src/infrastructure/persistence/cache_db.py`. Кэш открывается в случайном приватном подкаталоге `0700` под fd R22; имя создаётся через `os.mkdir(..., dir_fd=parent_fd)` с повтором при коллизии. Открыть child fd теми же флагами, ещё раз проверить `is_tmpfs`. SQLite получает `/proc/self/fd/<child_fd>/cache.db`, удерживаемый до `close`. Другие соединения не открывают этот файл. При отсутствии контракта ФС вернуть объект с `get -> None` и `put -> False`. Каждый объект используется на одной владеющей нити.

```python
from __future__ import annotations

from contextlib import closing
import sqlite3
from pathlib import Path

CAPACITY_BYTES = 64 * 1024 * 1024
PAGE_BYTES = 4096


def open_cache(runtime_dir: Path) -> CacheDb:
    directory: _CacheDirectory | None = None
    connection: sqlite3.Connection | None = None
    try:
        directory = _open_private_tmpfs(runtime_dir)
        fd_path = Path(f"/proc/self/fd/{directory.fd}/cache.db")
        connection = sqlite3.connect(fd_path)
        _configure(connection)
    except (OSError, sqlite3.Error, _CacheUnavailable):
        _release_setup(connection, directory)
        return CacheDb(connection=None, directory=None)
    return CacheDb(connection=connection, directory=directory)


def _scalar(connection: sqlite3.Connection, sql: str) -> object:
    with closing(connection.execute(sql)) as cursor:
        row: object = cursor.fetchone()
    if not isinstance(row, tuple) or len(row) != 1:
        raise _CacheUnavailable("unexpected cache pragma")
    return row[0]


def _configure(connection: sqlite3.Connection) -> None:
    _ = connection.execute(f"PRAGMA page_size = {PAGE_BYTES}").close()
    if _scalar(connection, "PRAGMA page_size") != PAGE_BYTES:
        raise _CacheUnavailable("unexpected cache page size")
    if _scalar(connection, "PRAGMA journal_mode = MEMORY") != "memory":
        raise _CacheUnavailable("cache requires in-memory rollback journal")
    _ = connection.execute("PRAGMA temp_store = MEMORY").close()
    if _scalar(connection, "PRAGMA temp_store") != 2:
        raise _CacheUnavailable("cache requires in-memory temp storage")
    limit = CAPACITY_BYTES // PAGE_BYTES
    if _scalar(connection, f"PRAGMA max_page_count = {limit}") != limit:
        raise _CacheUnavailable("unexpected cache capacity")
    with closing(connection.execute(
        "CREATE TABLE cache_entries (key TEXT PRIMARY KEY, value BLOB NOT NULL) STRICT"
    )):
        pass
    connection.commit()


class CacheDb:
    def __init__(
        self, connection: sqlite3.Connection | None, directory: _CacheDirectory | None,
    ) -> None:
        self._connection: sqlite3.Connection | None = connection
        self._directory: _CacheDirectory | None = directory

    def close(self) -> None:
        connection, directory = self._connection, self._directory
        self._connection, self._directory = None, None
        _release_setup(connection, directory)

    def get(self, key: str) -> bytes | None:
        connection = self._connection
        if connection is None:
            return None
        with closing(connection.execute(
            "SELECT value FROM cache_entries WHERE key = ?", (key,),
        )) as cursor:
            row: object = cursor.fetchone()
        if isinstance(row, tuple) and len(row) == 1 and isinstance(row[0], bytes):
            return row[0]
        return None

    def put(self, key: str, value: bytes) -> bool:
        connection = self._connection
        if connection is None or len(value) > CAPACITY_BYTES:
            return False
        try:
            with connection, closing(connection.execute(
                "INSERT INTO cache_entries VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )):
                pass
        except sqlite3.Error as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_FULL:
                raise
            return False
        return True
```

`_CacheDirectory` хранит `parent_fd: int`, `fd: int`, `name: str`. `_open_private_tmpfs(runtime_dir: Path) -> _CacheDirectory` владеет промежуточными fd до возврата результата и очищает их при любом отказе. `_release_setup(connection: sqlite3.Connection | None, directory: _CacheDirectory | None) -> None` сначала закрывает связь, затем в finally удаляет файлы частного каталога через `dir_fd`, закрывает child fd, удаляет каталог через parent fd и закрывает parent fd. Отказ очистки получает собственный diagnostic code. `_CacheUnavailable` — закрытый тип настройки. Политика заполнения первой версии — отклонить запись целиком. Старые значения читаются, по отклонённому новому ключу промах. `SQLITE_FULL` не прерывает пользовательскую операцию I12. 64 МиБ относятся к файлам экземпляра cache.db, включая потенциальные sidecars. MEMORY journal и MEMORY temp store убирают файловые sidecars, а память процесса измеряется отдельно. Живая fixture сверяет сумму `stat().st_size` во время заполнения. [Лимит SQLite](https://sqlite.org/limits.html#max_page_count) · [SQLite PRAGMA](https://www.sqlite.org/pragma.html)

**Контракт теста** — `tests/acceptance/g2/test_d14.py`. Заполнить cache крупными BLOB до `SQLITE_FULL`, сопоставить ответы чтения, сводку размеров и отсутствие journal/WAL/SHM на всём fixture. На обычной ФС нет файла и возвращаются промахи. При программном отказе конфигурации остаётся ноль созданных файлов. После close каталог удалён.

## K03

**Редактировать секреты перед экспортом контекста.** Цель — `src/infrastructure/research/secret_redactor.py`. Вход состоит из отдельных текстовых полей и явных secret values, собранных через разрешённый профиль. Каждый экспорт формирует один объект `RedactedExport`, из которого K04/K10 строят сетевой payload. Диагностика берёт только счётчик и размер. Заголовки API для авторизации остаются на отдельной границе провайдера.

```python
from dataclasses import dataclass
import re

_MARKER = "[REDACTED]"
_HEADER = re.compile(r"(?im)^(?:authorization|x-api-key)[ \t]*:[^\r\n]*")
_NAMED = re.compile(
    r"""(?i)\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)"""
    r"""["']?\s*[:=]\s*(?:"[^"\r\n]*"|'[^'\r\n]*'|[^\s,;}]+)"""
)
_PEM = re.compile(
    r"-----BEGIN ([A-Z ]*PRIVATE KEY)-----.*?-----END \1-----", re.DOTALL,
)
_TOKEN = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{16,})\b")


@dataclass(frozen=True, slots=True)
class RedactedExport:
    fields: tuple[str, ...]
    replacements: int


def redact_export(
    fields: tuple[str, ...], explicit_secret_values: tuple[str, ...],
) -> RedactedExport:
    secrets = sorted({value for value in explicit_secret_values if value},
                     key=lambda value: (-len(value), value))
    rules: list[re.Pattern[str]] = [_PEM, _HEADER, _NAMED, _TOKEN]
    if secrets:
        rules.append(re.compile("|".join(map(re.escape, secrets))))
    clean: list[str] = []
    count = 0
    for field in fields:
        for rule in rules:
            field, matches = rule.subn(_MARKER, field)
            count += matches
        if any(value in field for value in secrets):
            raise ValueError("export redaction could not be completed")
        clean.append(field)
    return RedactedExport(tuple(clean), count)
```

Поставить бюджет до вычисления regex. Максимум 256 КиБ UTF-8 на вход и выход экспортного пакета по общему контракту контекста. Для явных значений выбрать по реальной конфигурации границу количества и суммарных байтов, стартовая оценка 64 значения и 16 КиБ. При превышении весь экспорт отклоняется безопасным сообщением. Поля, которые затем склеивает adapter, сначала формируются в финальном текстовом виде и очищаются целиком, чтобы секрет не разбивался между частями. Редактор чётко покрывает явные значения в представленных строках и утверждённые форматы. Форматы сериализованных вложений, URL и escaped представления должны поступать отдельными проверенными правилами до их включения в экспорт. Логи получают только `replacements`, длину и идентификатор задания. На K04/K10 получить contract fixture с перехватом отправляемых байтов и capture логов на ошибке провайдера.

**Контракт теста** — `tests/acceptance/g5/test_k03.py`. Синтетические ключ, Authorization, токен в логе, литерал с regex-символами/Unicode, перекрывающиеся значения, переносы PEM и обычный текст. Все известные значения исчезают из outbound body и диагностик. Маркер сохраняет соседний безвредный текст. При отказе бюджета и исключении провайдера исходный export нигде не сериализуется в диагностике.

## P01

**Закодировать и разобрать бинарный PTY-кадр.** Цель — `src/contracts/pty_frame.py`. Заголовок занимает 17 байт. `0x01` идёт от сервера к клиенту, `0x02` в обратном направлении. UUID берётся из сетевого порядка `UUID.bytes`, payload хранится байт-в-байт. Верхняя граница payload равна 32 КиБ.

```python
from dataclasses import dataclass
from enum import IntEnum
from uuid import UUID

HEADER_BYTES = 17
MAX_PAYLOAD_BYTES = 32 * 1024


class _PtyFrameKind(IntEnum):
    OUTPUT = 0x01
    INPUT = 0x02


PtyFrameKind = _PtyFrameKind


@dataclass(frozen=True, slots=True)
class PtyFrame:
    kind: PtyFrameKind
    pty_id: UUID
    payload: bytes


def encode_pty_frame(frame: PtyFrame) -> bytes:
    if len(frame.payload) > MAX_PAYLOAD_BYTES:
        raise ValueError("PTY payload too large")
    return bytes((frame.kind,)) + frame.pty_id.bytes + frame.payload


def decode_pty_frame(raw: bytes, *, expected: PtyFrameKind) -> PtyFrame:
    if not HEADER_BYTES <= len(raw) <= HEADER_BYTES + MAX_PAYLOAD_BYTES:
        raise ValueError("invalid PTY frame length")
    if raw[0] != int(expected):
        raise ValueError("unexpected PTY frame kind")
    return PtyFrame(expected, UUID(bytes=raw[1:HEADER_BYTES]), raw[HEADER_BYTES:])
```

Пустой payload допустим на wire и не требует записи. Gateway проверяет principal, направление и право на указанный PTY до ввода. Клиент W06 проверяет размер, направление и UUID активного потока. P07 режет поток на payload ≤ 32 КиБ до encode. Python-кодек в `contracts` не зависит от инфраструктуры PTY.

**Контракт теста** — `tests/acceptance/g9/test_p01.py`. Фиксированный UUID `00112233-4455-6677-8899-aabbccddeeff`, эталон hex в обоих направлениях, payload с ESC и байтом UTF-8 из середины символа. Round trip, пустой payload, лимит, лимит + 1, 16-байтный заголовок и неизвестный тип. Fixture повторяется в W06 на TypeScript.

## T01

**Вернуть дельту событий либо resync.** Цель — `src/presentation/transport/event_ring.py`. Один экземпляр на авторизованный поток проекта и одну boot-эпоху. Его владелец — loop. Использовать существующий `contracts.snapshot_dto.EventDelta`. Нумерация стартует с 1. Нулевой cursor читает всё новое, пока первая запись ещё в окне. После вытеснения `since == oldest - 1` остаётся валидным. Ранний или будущий курсор возвращает resync. Верхнюю границу seq установить в диапазоне безопасных JS integers. Count cap выбирается при создании. Byte cap и размер одного события согласовать с лимитами W01; пример ниже учитывает сериализованный размер.

```python
from collections import deque
from dataclasses import dataclass
from typing import Literal

import msgspec

from contracts.snapshot_dto import EventDelta


@dataclass(frozen=True, slots=True)
class _EventBatch:
    latest_seq: int
    events: tuple[EventDelta, ...]


@dataclass(frozen=True, slots=True)
class _ResyncRequired:
    latest_seq: int
    reason: Literal["too_old", "ahead"]


EventBatch = _EventBatch
ResyncRequired = _ResyncRequired
type CatchupResult = _EventBatch | _ResyncRequired


class EventRing:
    def __init__(self, capacity: int, byte_capacity: int) -> None:
        if min(capacity, byte_capacity) < 1:
            raise ValueError("ring capacity must be positive")
        self._entries: deque[tuple[EventDelta, int]] = deque()
        self._capacity: int = capacity
        self._byte_capacity: int = byte_capacity
        self._bytes: int = 0
        self._seq: int = 0

    @property
    def latest_seq(self) -> int:
        return self._seq

    def append(self, event_type: str, body_json: str) -> EventDelta:
        seq = self._seq + 1
        if seq > 2**53 - 1:
            raise OverflowError("event epoch exhausted")
        if len(event_type) + len(body_json) > self._byte_capacity:
            raise ValueError("event is larger than history")
        event = EventDelta(seq=seq, event_type=event_type, body_json=body_json)
        size = len(msgspec.json.encode(event))
        if size > self._byte_capacity:
            raise ValueError("event is larger than history")
        while self._entries and (
            len(self._entries) == self._capacity
            or self._bytes + size > self._byte_capacity
        ):
            self._bytes -= self._entries.popleft()[1]
        self._entries.append((event, size))
        self._bytes += size
        self._seq = seq
        return event

    def catchup(self, since_seq: int) -> CatchupResult:
        if since_seq < 0:
            raise ValueError("negative event cursor")
        latest = self._seq
        if since_seq > latest:
            return ResyncRequired(latest, "ahead")
        oldest = self._entries[0][0].seq if self._entries else latest + 1
        if since_seq < oldest - 1:
            return ResyncRequired(latest, "too_old")
        events: list[EventDelta] = []
        for event, _size in reversed(self._entries):
            if event.seq <= since_seq:
                break
            events.append(event)
        return EventBatch(latest, tuple(reversed(events)))
```

Вызов `append` выполняется целиком на loop проекта. T04 отвечает за общий snapshot watermark и собранное состояние. W01 передаёт boot-эпоху при handshake либо вынуждает snapshot при переподключении к неопознанной эпохе. W05 сравнивает эпоху до catchup. Курсор старого процесса с тем же числом может иначе пройти как валидный. Отказы публикации oversized событием видны publisher, а T04 должен выбрать ограниченный event metadata до commit публикации.

**Контракт теста** — `tests/acceptance/g3/test_t01.py`. Кольцо на 2 элемента с seq 1–3, `since=0` → resync, `since=1` → события 2/3, `since=3` → пусто, `since=4` → resync. Проверить пустое кольцо, отрицательное значение, byte cap, отказ oversized без расхода seq и монотонность после вытеснения. На T04/W05 отдельный барьерный тест snapshot → publish → subscribe и рестарт с совпадающим числовым курсором.

## T02

**Декодировать запрос JSON-RPC.** Цель — `src/presentation/transport/rpc_decoder.py`. Вход — один текстовый кадр UTF-8 до значения, согласованного с W01. Предлагаемый максимум 256 КиБ. Выход — типизированный request или error с корреляцией id. Сохранить различие между отсутствующим id у уведомления и явно указанным `null`. Целое id укладывается в точный диапазон JS, `bool` и дроби отклоняются. Основной AConsole API использует объект params, для batch и positional args нужны отдельные контракты.

```python
import json
from dataclasses import dataclass
from typing import Never, TypeGuard

import msgspec

from contracts.rpc_catalog import RpcCatalog
from core.errors.error_code import ErrorCode

MAX_FRAME_BYTES = 256 * 1024
type RpcId = int | str | None


@dataclass(frozen=True, slots=True)
class _RpcRequest:
    request_id: RpcId
    notification: bool
    method: str
    params: msgspec.Raw | None


@dataclass(frozen=True, slots=True)
class _RpcDecodeError:
    code: ErrorCode
    request_id: RpcId = None
    suppress_response: bool = False


RpcRequest = _RpcRequest
RpcDecodeError = _RpcDecodeError


def _pairs(items: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in items:
        if name in result:
            raise ValueError("duplicate JSON member")
        result[name] = value
    return result


def _reject_constant(value: str) -> Never:
    raise ValueError("non-finite JSON number")


def _id_valid(value: object) -> TypeGuard[RpcId]:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return abs(value) <= 2**53 - 1
    return value is None or isinstance(value, str)


def decode_rpc(
    raw: bytes, live: frozenset[str] = frozenset(RpcCatalog.LIVE),
) -> RpcRequest | RpcDecodeError:
    if len(raw) > MAX_FRAME_BYTES:
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    try:
        parsed: object = json.loads(
            raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError):
        return RpcDecodeError(ErrorCode.PARSE_ERROR)
    if not _is_json_object(parsed):
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    obj = parsed
    token = obj.get("id")
    method = obj.get("method")
    if (
        obj.get("jsonrpc") != "2.0" or not isinstance(method, str)
        or not method or not _id_valid(token)
    ):
        return RpcDecodeError(ErrorCode.INVALID_REQUEST)
    identity = token
    notification = "id" not in obj
    if method not in live:
        return RpcDecodeError(ErrorCode.METHOD_NOT_FOUND, identity, notification)
    if "params" not in obj:
        return RpcRequest(identity, notification, method, None)
    params = obj["params"]
    if not isinstance(params, dict):
        return RpcDecodeError(ErrorCode.INVALID_PARAMS, identity, notification)
    try:
        serialized = msgspec.json.encode(params)
    except (ValueError, OverflowError, RecursionError):
        return RpcDecodeError(ErrorCode.INVALID_PARAMS, identity, notification)
    return RpcRequest(identity, notification, method, msgspec.Raw(serialized))
```

Здесь `_pairs` гарантирует строковые ключи. `_is_json_object(value: object) -> TypeGuard[dict[str, object]]` проверяет dict и строковые ключи. Повторная сериализация фиксирует ограниченный named-params DTO. При реализации дополнить строгое числовое декодирование `parse_float` с `math.isfinite`, поскольку `1e999` иначе может стать infinity. Проверить суррогаты в method/id до построения ответа, чтобы ошибку можно было сериализовать. При некорректном конверте или parse error ответ получает null id. T05 декодирует `params` строго в конкретный DTO каталога и маппит нарушение в `INVALID_PARAMS`. Любой вызов маршрута, включая notification, проходит T03 до use case. Ответ notification опускается. W02 добавляет будущие методы в единый каталог, а вход принимает только live методы. [Спецификация JSON-RPC 2.0](https://www.jsonrpc.org/specification)

**Контракт теста** — `tests/acceptance/g3/test_t02.py`. `id=4`, строковый id, явный null и notification. Синтаксическая ошибка, неверный UTF-8, лишний хвост, duplicate id, одиночный scalar, batch, неверная версия, bool/float/огромный id, dead/unknown method, params as string, null или array и превышение лимита. Проверка связки с T05 подтверждает отказ неизвестного поля DTO по его строгой схеме и отсутствие вызова обработчика при любом ошибочном входе.

## R27

**Отправлять клиентский запрос с корреляционным ID.** Связь с T02 и W05. Цель — `src/presentation/client/src/transport/ws_client.ts`. Текущий клиент отправляет `params: string` и не указывает id. Эта карточка исправляет только формирование исходящего запроса. Вход использует существующий `LiveRpcMethod`, тип параметров выводится из генерируемых контрактов там, где DTO уже определён. В общем low-level входе использовать строго объект JSON. W04/W05 получают выданный ID для отдельного pending-входа.

```typescript
type JsonValue =
  | null | boolean | number | string
  | readonly JsonValue[]
  | { readonly [key: string]: JsonValue };
type RpcParams = Readonly<Record<string, JsonValue>>;

private nextRequestId = 1;

request(method: LiveRpcMethod, params: RpcParams = {}): number | null {
  const socket = this.socket;
  if (socket === null || socket.readyState !== WebSocket.OPEN) {
    return null;
  }
  const id = this.nextRequestId;
  if (!Number.isSafeInteger(id)) {
    throw new RangeError("RPC request ids exhausted");
  }
  socket.send(JSON.stringify({ jsonrpc: "2.0", id, method, params }));
  this.nextRequestId = id + 1;
  return id;
}
```

Проверить существующих callers перед сменой сигнатуры. На текущем снимке у `src/presentation/client/src` нет вызовов `.request(...)`. Transport owner сохраняет возрастающий id на время жизни объекта; привязка pending map к экземпляру сокета добавляется W04/W05. Поток JSON notifications, если потребуется клиенту, получает отдельный явно названный вход.

**Контракт теста** — `src/presentation/client/tests/g10/R27.test.ts`. Fake WS, закрытое соединение не отправляет и не расходует id, два открытых вызова дают 1 и 2 с объектом params. Отправляемые байты совместимы с T02 на общем wire fixture. Входом W05 остаются закрытие старого соединения, reconnect и курсор.
