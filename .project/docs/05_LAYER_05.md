# Слой 5 из 26 · AConsole 0.2.0

В слое три вершины со статусом `waiting`. Оценка 40 минут относится к локальным правкам в этих трёх карточках. Сюда не входят тестирование, подготовка окружения и инфраструктурная предпосылка S10 из слоя 2. После выполнения собственных зависимостей D09, P06 и S09 можно брать параллельно. [Дашборд](plan/DASHBOARD.md#L75) · [Правила приёмки](03_DAG_H.md#выполнение)

| Карточка | Предшественники | Оценка | Выход | Прямые потребители |
|---|---|---:|---|---|
| [D09](#d09) | D08 | 15 мин | Ревизия state 0005 с графом кода, FTS, графом знаний и прогонами качества | D10, I01, G2 |
| [P06](#p06) | P05 | 10 мин | Менеджер PTY по session ID с ожидаемым завершением процесса | P07, P13, B03, T13, G9 |
| [S09](#s09) | S04, S06, S10 | 15 мин | Откат по свежему предпросмотру, одноразовому разрешению и подтверждённому праву writer | W20, G4 |

## D09

**Добавить ревизию индекса.** Целевой файл `aconsole_prototype/src/infrastructure/persistence/migrations/state/versions/0005_index.py`. Использовать существующий `state.upgrade.upgrade(path, "0004")` и сохранить контрольные строки `concept_documents` и `concept_revisions`. Готовность D08 определяется журналом. [D08](plan/G2.md#d08) · [D09](plan/G2.md#d09) · [Вход state upgrade](../../aconsole_prototype/src/infrastructure/persistence/migrations/state/upgrade.py)

**Граница владения.** D09 создаёт только схему в state.db одного проекта. I01 строит инвентарь, I06 заменяет строки по относительному POSIX `path` в одной транзакции writer, I23 читает FTS через scoped reader проекта. Code edges и KB edges используют разные наборы FK. FTS хранит `content_snippet` с `unicode61`. I06 удаляет FTS по точному path и вставляет новую запись тем же commit, что symbols/edges. Индекс телеметрии создаёт D10. [Досье Gate 2](<../version 0.2.x/Gate 2 Checklist.md#L368>) · [I06](06_LAYERS_06-12.md#i06) · [I23](06_LAYERS_06-12.md#i23)

**Код ревизии.** Перенести в целевой файл, сохранить типы, имена и порядок. Savepoint нужен для отката DDL самой ревизии при ошибке, поскольку текущий state env использует режим SQLite без явно включённого transactional DDL. Alembic отдельно записывает номер ревизии.

```python
from collections.abc import Generator
from contextlib import contextmanager

from alembic import op

revision: str = "0005"
down_revision: str = "0004"
branch_labels: str | None = None
depends_on: str | None = None

_SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE code_files (
        path TEXT PRIMARY KEY,
        language TEXT NOT NULL,
        interface_hash TEXT NOT NULL,
        body_hash TEXT NOT NULL,
        loc INTEGER NOT NULL DEFAULT 0,
        complexity_cc REAL NOT NULL DEFAULT 0.0,
        last_indexed_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE code_symbols (
        symbol_id TEXT PRIMARY KEY,
        file_path TEXT NOT NULL REFERENCES code_files(path) ON DELETE CASCADE,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        line_start INTEGER NOT NULL,
        line_end INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE code_edges (
        src_symbol_id TEXT NOT NULL REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
        dst_symbol_id TEXT NOT NULL REFERENCES code_symbols(symbol_id) ON DELETE CASCADE,
        kind TEXT NOT NULL CHECK(kind IN ('imports', 'calls', 'inherits', 'project_ref')),
        PRIMARY KEY (src_symbol_id, dst_symbol_id, kind)
    ) STRICT
    """,
    """
    CREATE VIRTUAL TABLE files_fts USING fts5(path, content_snippet, tokenize='unicode61')
    """,
    """
    CREATE TABLE kb_nodes (
        kb_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('adr', 'fact', 'module_note')),
        title TEXT NOT NULL,
        vault_rel_path TEXT NOT NULL UNIQUE,
        verified_commit_oid TEXT,
        content_blake2b TEXT NOT NULL,
        updated_at_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    """
    CREATE TABLE kb_edges (
        src_kb_id TEXT NOT NULL REFERENCES kb_nodes(kb_id) ON DELETE CASCADE,
        dst_kb_id TEXT NOT NULL REFERENCES kb_nodes(kb_id) ON DELETE CASCADE,
        kind TEXT NOT NULL DEFAULT 'relates',
        PRIMARY KEY (src_kb_id, dst_kb_id)
    ) STRICT
    """,
    """
    CREATE TABLE quality_runs (
        run_id TEXT PRIMARY KEY,
        tier INTEGER NOT NULL CHECK(tier IN (0, 1, 2, 3)),
        stack_profile TEXT NOT NULL,
        passed INTEGER NOT NULL CHECK(passed IN (0, 1)),
        findings_count INTEGER NOT NULL DEFAULT 0,
        findings_json TEXT NOT NULL DEFAULT '[]',
        duration_ms INTEGER NOT NULL,
        commit_oid TEXT,
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT
    """,
    "CREATE INDEX idx_code_symbols_file ON code_symbols(file_path)",
)


@contextmanager
def _ddl_batch() -> Generator[None]:
    op.execute("SAVEPOINT aconsole_index_0005")
    try:
        yield
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_index_0005")
        raise
    finally:
        op.execute("RELEASE SAVEPOINT aconsole_index_0005")


def upgrade() -> None:
    with _ddl_batch():
        for statement in _SCHEMA:
            op.execute(statement)


def downgrade() -> None:
    with _ddl_batch():
        op.execute("DROP INDEX idx_code_symbols_file")
        for table in (
            "quality_runs", "kb_edges", "kb_nodes", "files_fts",
            "code_edges", "code_symbols", "code_files",
        ):
            op.drop_table(table)
```

**Проверка.** Путь будущего теста `aconsole_prototype/tests/acceptance/g2/test_d09.py`. В fixture концепции взять status `draft`, research_mode `manual` и author_role `human`. Для графа из двух файлов взять `python.files` в index-cases, назначить ID `py:main:import:greet` и `py:leaf:greet`. Синтетическая строка import нужна как допустимый FK endpoint. [Фикстура](plan/reference/index-cases.json)

| Вход | Доказательство |
|---|---|
| 0004 → 0005 | По `alembic_version` видна 0005. Концепция и ревизия совпали по всем полям. Шесть обычных таблиц имеют STRICT, FTS — virtual table. |
| Графы и качество | При FK=ON вставка с неизвестным code symbol отклоняется. Удаление файла удаляет его symbols и edges каскадом. Code symbol ID не удовлетворяет KB FK. Повтор vault_rel_path и quality tier=4 отклоняются. |
| FTS | Вставить `(path, content_snippet)` для `pkg/leaf.py`. `SELECT path FROM files_fts WHERE files_fts MATCH ?` с `greet` возвращает `pkg/leaf.py`. `PRAGMA index_info(idx_code_symbols_file)` указывает на file_path. |
| Повтор, сбой и downgrade | Повторный upgrade 0005 сохраняет контрольные записи. На отдельной копии downgrade до 0004 удаляет таблицы 0005, сохраняя концепции. Инъекция ошибки FTS после трёх CREATE откатывает DDL 0005; предыдущее значение alembic_version сохраняется. |

Из `aconsole_prototype/`.

```bash
python -m pytest tests/acceptance/g2/test_d09.py -q
```

Передать D10 ревизию 0005, I01 поля инвентаря, I06/I23 имя поля FTS и правила записи. В evidence приложить номера ревизий, результат MATCH и ID сохранённой ревизии концепции.

## P06

**Привязать жизненный цикл PTY к рабочей сессии.** Целевой файл `aconsole_prototype/src/infrastructure/pty/pty_manager.py`. Один менеджер живёт на event loop проекта и владеет процессами по `session_id`. P13 передаёт factory, создающий `PtySession` через `ExecutionServices.agent(..., on_output=emit, ...)`. `start()` вызывает менеджер. T13/T14 проверяют права подписки, остановки, resize и ввода до получения handle. P07 принимает raw bytes, W01 владеет очередями и пределом для каждого подключения. [P05](plan/G9.md#p05) · [P06](plan/G9.md#p06) · [PtySession](../../aconsole_prototype/src/infrastructure/pty/pty_session.py) · [Остановка runtime](../../aconsole_prototype/src/infrastructure/runtime/process_wait.py)

**Граница владения.** Один слот на сессию резервируется до первого await. Повторный start получает тот же handle. Отписка WS удаляет только sink; история остаётся в ring PTY. При явном stop слот становится stopping. Менеджер закрывает master и снимает callbacks через `PtySession.close()`, затем завершает живой child и ждёт reap. Только после этого удаляется слот и разрешается повторный start. Естественный EOF тоже освобождает слот. Смена профиля проходит stop → start и получает новый PTY UUID.

```python
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.process_wait import terminate_and_reap

type Sink = Callable[[bytes], None]
type Factory = Callable[[Sink], PtySession]

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _PtyHandle:
    pty_id: UUID
    pid: int


PtyHandle = _PtyHandle


@dataclass(slots=True)
class _Entry:
    pty_id: UUID
    session: PtySession
    startup: asyncio.Task[PtyHandle] | None = None
    stopping: asyncio.Task[int] | None = None
    watcher: asyncio.Task[None] | None = None
    sinks: dict[UUID, Sink] = field(default_factory=dict)


class PtyManager:
    def __init__(self) -> None:
        self._entries: dict[str, _Entry] = {}

    async def start(self, session_id: str, build: Factory) -> PtyHandle:
        entry = self._entries.get(session_id)
        if entry is None:
            pty_id = uuid4()

            def emit(chunk: bytes) -> None:
                current = self._entries.get(session_id)
                if current is not None and current.pty_id == pty_id:
                    self._deliver(current, chunk)

            entry = _Entry(pty_id, build(emit))
            self._entries[session_id] = entry
            entry.startup = asyncio.create_task(self._start(session_id, entry))
        if entry.stopping is not None:
            raise RuntimeError("PTY is stopping")

        startup = entry.startup
        assert startup is not None
        handle = await asyncio.shield(startup)
        if self._entries.get(session_id) is not entry or entry.stopping is not None:
            raise RuntimeError("PTY stopped during start")
        return handle

    async def _start(self, session_id: str, entry: _Entry) -> PtyHandle:
        try:
            pid = await entry.session.start()
        except BaseException:
            entry.session.close()
            if entry.stopping is None:
                self._forget(session_id, entry)
            raise
        entry.watcher = asyncio.create_task(self._watch(session_id, entry))
        return PtyHandle(entry.pty_id, pid)

    async def _watch(self, session_id: str, entry: _Entry) -> None:
        await entry.session.wait_closed()
        if entry.stopping is None:
            self._forget(session_id, entry)

    def subscribe(self, session_id: str, pty_id: UUID, sink: Sink) -> UUID:
        entry = self._require_running(session_id, pty_id)
        subscription_id = uuid4()
        history = entry.session.ring.snapshot()
        if history:
            sink(history)
        entry.sinks[subscription_id] = sink
        return subscription_id

    def unsubscribe(self, session_id: str, subscription_id: UUID) -> None:
        entry = self._entries.get(session_id)
        if entry is not None:
            _ = entry.sinks.pop(subscription_id, None)

    def get_session(self, session_id: str, pty_id: UUID) -> PtySession:
        return self._require_running(session_id, pty_id).session

    def _require_running(self, session_id: str, pty_id: UUID) -> _Entry:
        entry = self._entries.get(session_id)
        if entry is None or entry.pty_id != pty_id or entry.stopping is not None:
            raise LookupError("PTY is unavailable")
        startup = entry.startup
        if startup is None or not startup.done() or entry.session.master_fd is None:
            raise LookupError("PTY is unavailable")
        return entry

    async def stop(self, session_id: str) -> int | None:
        entry = self._entries.get(session_id)
        if entry is None:
            return None
        stopping = entry.stopping
        if stopping is None or (
            stopping.done() and not stopping.cancelled() and stopping.exception() is not None
        ):
            stopping = asyncio.create_task(self._stop(session_id, entry))
            entry.stopping = stopping
        return await asyncio.shield(stopping)

    async def _stop(self, session_id: str, entry: _Entry) -> int:
        startup = entry.startup
        assert startup is not None
        try:
            _ = await asyncio.shield(startup)
        except Exception:
            self._forget(session_id, entry)
            raise
        child = entry.session.child
        assert child is not None
        entry.session.close()
        if child.returncode is None:
            await terminate_and_reap(child)
        code = await entry.session.wait_closed()
        if entry.watcher is not None:
            await entry.watcher
        self._forget(session_id, entry)
        return code

    def _forget(self, session_id: str, entry: _Entry) -> None:
        entry.sinks.clear()
        if self._entries.get(session_id) is entry:
            del self._entries[session_id]

    def _deliver(self, entry: _Entry, chunk: bytes) -> None:
        for subscription_id, sink in tuple(entry.sinks.items()):
            try:
                sink(chunk)
            except Exception:
                _ = entry.sinks.pop(subscription_id, None)
                _LOG.warning("PTY subscriber could not accept output")
```

Factory не публикует байты до start. `PtySession.start()` по действующему контракту сам освобождает частично открытые дочерние ресурсы при отказе. Отмена ожидания одного клиента не гасит принятый stop, новый start до reap отклоняется. Если reap завершился ошибкой, слот сохраняется и следующий stop может повторить cleanup. Callback sink выполняется синхронно, только кладёт данные в принадлежащую соединению очередь. История передаётся перед подпиской на live в том же turn цикла. B03 при выключении ждёт стопы всех PTY своего проекта.

**Проверка.** `aconsole_prototype/tests/acceptance/g9/test_p06.py`.

| Сценарий | Доказательство |
|---|---|
| Два конкурентных start | Factory/start вызваны один раз, handle/PID/UUID совпадают. |
| Два sink и disconnect | Снять A, B получает новый маркер от того же PID. Reconnect получает историю и один экземпляр каждого нового chunk. |
| Два stop и отмена одного waiter | Один cleanup, start ждёт освобождения слота и получает отказ, после reap можно открыть новый UUID. |
| Отказ start, естественный EOF, отказ reap | После отказа start и EOF можно открыть новый PTY. После отказа reap слот остаётся занятым до следующего успешного cleanup. |
| Реальный helper | После stop есть exit code, master закрыт, callbacks сняты. Live приёмка настоящего sandbox отдельно в G9. |

Из `aconsole_prototype/`.

```bash
python -m pytest tests/acceptance/g9/test_p06.py -q
```

Передать P13 контракт factory, P07 raw подписку с UUID, B03 stop с ожиданием, T13/T14 scoped lookup. В отчёте сохранить PID до и после disconnect и exit code при stop. [P07](06_LAYERS_06-12.md#p07) · [P13](07_LAYERS_13-19.md#p13) · [B03](07_LAYERS_13-19.md#b03) · [T13](07_LAYERS_13-19.md#t13)

## S09

**Применить подтверждённый откат.** Целевой файл `aconsole_prototype/src/application/use_cases/restore_checkpoint.py`. В application находятся оркестрация, typed вход и порты. S04 создаёт shadow checkpoint, S06 погашает разрешение через `ConsumeConfirmToken.execute(session, token_id, action_digest)`, S10 применяет проверенный план к рабочему дереву. Проверку scope, право writer и замок связывает тот же владелец сессии, через которого идут другие изменения worktree. [S04](plan/G4.md#s04) · [S06](plan/G4.md#s06) · [S09](plan/G4.md#s09) · [S10](#s10) · [S06 API](../../aconsole_prototype/src/application/use_cases/consume_confirm_token.py)

| Данные | Кто формирует и как использовать |
|---|---|
| Preview | Сервер получает scoped checkpoint по ID и trust ref S04, сохраняет `preview_id`, project/session, checkpoint ID/ref/commit OID, stamp B и expiry. W20 получает server-issued ID, список согласованных изменений и stamp как opaque данные. Браузер при apply передаёт только preview ID и token ID. |
| Stamp B | `head_oid`, SHA‑256 фактических байтов пользовательского index, digest scoped worktree. Последний кодирует отсортированные относительные пути, режимы, типы и content digests, включая добавленные файлы, которые попали в план. Symlink учитывается по данным ссылки. При том же HEAD staged и unstaged правки меняют stamp. |
| Подтверждение | Digest связывает версию операции, preview ID, scope, checkpoint ID/ref/OID и три поля stamp. При выдаче токена использовать ту же функцию, что и при apply. S06 принимает подтверждённую сессию и проверяет собственный TTL. Срок preview проверяется отдельно. |
| Эффект | Перезаписать только утверждённый набор путей рабочего дерева. HEAD, обычные refs и пользовательский index байт-в-байт сохраняются, поэтому staged состояние после операции может отличаться от новых worktree bytes. Перед первой записью S04 создаёт страховочный снимок B. |
| Evidence | Durable запись started содержит operation ID, scope и digest. После создания backup присоединить ref к started перед первой записью. После проверки результата одна запись переходит в succeeded, при сбое в failed. Если запись аудита недоступна после Git эффекта, вернуть outcome_unknown с operation ID и backup ref. Reconcile перечитывает дерево и открытую запись. |

**Код оркестрации.** `RestoreRepository.get_for` ограничен проектом и сессией principal. `lock_writer` проверяет текущую writer lease и удерживает scoped lock через prepare, применение и проверку результата. `prepare` S10 выполняет только чтение и валидацию. `apply_verified` повторно проверяет stamp непосредственно перед записью. После успешного consume токен считается использованным и при ошибке, повтор требует новый preview и подтверждение.

```python
from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal, Protocol

from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type Status = Literal["succeeded", "failed", "outcome_unknown"]
type Failure = Literal["backup_failed", "backup_audit_failed", "apply_failed", "audit_failed"]


@dataclass(frozen=True, slots=True)
class _Actor:
    project_id: str
    session_id: str
    tab_id: str


@dataclass(frozen=True, slots=True)
class _Stamp:
    head_oid: str | None
    index_digest: str
    worktree_digest: str


@dataclass(frozen=True, slots=True)
class _Preview:
    preview_id: str
    project_id: str
    session_id: str
    checkpoint_id: str
    checkpoint_ref: str
    checkpoint_oid: str
    expected: _Stamp
    expires_at_ms: int


@dataclass(frozen=True, slots=True)
class _PreparedRestore:
    plan_digest: str
    expected: _Stamp


@dataclass(frozen=True, slots=True)
class _RestoreResult:
    operation_id: str
    status: Status
    backup_ref: str | None
    reason: Failure | None = None


Actor = _Actor
Stamp = _Stamp
Preview = _Preview
PreparedRestore = _PreparedRestore
RestoreResult = _RestoreResult


class _LockedWorktree(Protocol):
    async def prepare(self, preview: Preview) -> PreparedRestore: ...
    async def backup(self, expected: Stamp) -> str: ...
    async def apply_verified(self, plan: PreparedRestore) -> None: ...


class _Worktrees(Protocol):
    def lock_writer(self, actor: Actor) -> AbstractAsyncContextManager[_LockedWorktree]: ...


class _Repository(Protocol):
    async def get_for(self, actor: Actor, preview_id: str) -> Preview: ...
    async def begin(self, actor: Actor, preview: Preview, digest: str) -> str: ...
    async def attach_backup(self, operation_id: str, backup_ref: str) -> None: ...
    async def finish(self, operation_id: str, *, failure: Failure | None) -> None: ...


class _Clock(Protocol):
    def epoch_ms(self) -> int: ...


def action_digest(preview: Preview) -> str:
    payload = (
        "checkpoint.restore.v1", preview.preview_id, preview.project_id,
        preview.session_id, preview.checkpoint_id, preview.checkpoint_ref,
        preview.checkpoint_oid, preview.expected.head_oid,
        preview.expected.index_digest, preview.expected.worktree_digest,
        preview.expires_at_ms,
    )
    canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


class RestoreCheckpoint:
    def __init__(
        self, repository: _Repository, worktrees: _Worktrees,
        confirm: ConsumeConfirmToken, clock: _Clock,
    ) -> None:
        self._repository: _Repository = repository
        self._worktrees: _Worktrees = worktrees
        self._confirm: ConsumeConfirmToken = confirm
        self._clock: _Clock = clock

    async def execute(self, actor: Actor, preview_id: str, token_id: str) -> RestoreResult:
        preview = await self._repository.get_for(actor, preview_id)
        if (preview.project_id, preview.session_id) != (actor.project_id, actor.session_id):
            raise AconsoleError(
                code=ErrorCode.SCOPE_VIOLATION,
                category=ErrorCategory.SECURITY,
                message="Restore preview is outside the session scope",
            )

        refusal: AconsoleError | None = None
        async with self._worktrees.lock_writer(actor) as workspace:
            try:
                return await self._execute_locked(workspace, actor, preview, token_id)
            except AconsoleError as error:
                refusal = error
        assert refusal is not None
        raise refusal

    async def _execute_locked(
        self, workspace: _LockedWorktree, actor: Actor, preview: Preview, token_id: str,
    ) -> RestoreResult:
        if self._clock.epoch_ms() >= preview.expires_at_ms:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Restore preview expired",
            )
        plan = await workspace.prepare(preview)
        if plan.expected != preview.expected:
            raise AconsoleError(
                code=ErrorCode.MERGE_PREVIEW_STALE,
                category=ErrorCategory.VALIDATION,
                message="Worktree changed after restore preview",
            )
        digest = action_digest(preview)
        _ = await asyncio.to_thread(self._confirm.execute, actor, token_id, digest)
        operation_id = await self._repository.begin(actor, preview, digest)
        return await self._apply(operation_id, workspace, plan)

    async def _apply(
        self, operation_id: str, workspace: _LockedWorktree, plan: PreparedRestore,
    ) -> RestoreResult:
        backup_ref: str | None = None
        stage: Failure = "backup_failed"
        failure: Failure | None = None
        try:
            backup_ref = await workspace.backup(plan.expected)
            stage = "backup_audit_failed"
            await self._repository.attach_backup(operation_id, backup_ref)
            stage = "apply_failed"
            await workspace.apply_verified(plan)
        except Exception:
            failure = stage
        return await self._finish(operation_id, backup_ref, failure=failure)

    async def _finish(
        self, operation_id: str, backup_ref: str | None, *, failure: Failure | None,
    ) -> RestoreResult:
        try:
            await self._repository.finish(operation_id, failure=failure)
        except Exception:
            return RestoreResult(operation_id, "outcome_unknown", backup_ref, "audit_failed")
        status: Status = "succeeded" if failure is None else "failed"
        return RestoreResult(operation_id, status, backup_ref, failure)
```

Замороженный AconsoleError поднимается после выхода из lock-контекста. Это позволяет генераторному адаптеру lock освободить ресурс без попытки изменить traceback исключения. Ошибки scoped доступа используют существующий `SCOPE_VIOLATION`. `MERGE_PREVIEW_STALE` используется для несовпавшего stamp и истекшего preview. S06 сам выдаёт `CONFIRM_TOKEN_INVALID` для непригодного разрешения. В `finish` сохранить безопасный код причины и ref снимка. Отмена после consume требует отдельного terminal handling. Task выполнения принадлежит lifecycle владельца worktree, удерживает lock до завершения или остановки S10 и переживает отключение клиентского WS. Если демон прервали после записи файлов, durable started с backup ref остаётся входом для reconcile.

**Проверка.** `aconsole_prototype/tests/acceptance/g4/test_s09.py` вызывает настоящий use case с S10 в своём временном репозитории. Отдельно тестировать порты с fake clock и управляемыми отказами.

| Сценарий | Что фиксировать |
|---|---|
| Свежий preview B → A | Вернулись старые имена и байты, исчезли добавленные пути из согласованного набора. HEAD, обычные refs и index совпадают. Есть один success audit и доступный backup ref. |
| Staged либо unstaged правка после preview | HEAD тот же. Ошибка stale приходит до consume, backup и первой записи дерева. Токен остаётся непогашенным. |
| Replay и конкурентные запросы | Два apply с одним token ID дают максимум одно изменение и один success audit. Если после первого изменился stamp, повтор может отказать как stale до S06. Отдельно проверить повтор при заново восстановленном stamp B, чтобы получить отказ самого S06. |
| Чужая сессия и изменённый checkpoint ref | Scope или несовпадение сохранённого checkpoint OID отклоняются до consume. |
| Сбой применения | Ref страховочного снимка возвращается даже при частичной записи. Success audit отсутствует. |
| Сбой аудита после записи | Ответ outcome_unknown с operation ID и backup ref. Операция не запускается повторно тем же подтверждением. |

Из `aconsole_prototype/`.

```bash
python -m pytest tests/acceptance/g4/test_s09.py -q
```

### S10

**Подготовить и применить план файловых изменений.** Отдельная предпосылка слоя 2. Целевой файл `aconsole_prototype/src/infrastructure/git/checkpoint_restore_adapter.py`, независимый тест `aconsole_prototype/tests/acceptance/g4/test_s10.py`. Использовать S04 для backup и доверенный Git reader для разрешения ref, чтения дерева и blob. Существующий `WorktreeGit.run` проверяет allowlist. Для чтения объектов добавить только узкие разрешённые операции доверенного порта S03, если их нет в применяемой ревизии. [Каноническая карточка S10](plan/G4.md#s10) · [Текущий WorktreeGit](../../aconsole_prototype/src/infrastructure/git/worktree_git.py) · [S04 checkpoint engine](../../aconsole_prototype/src/infrastructure/git/checkpoint_engine.py)

1. Под удерживаемым writer lock разрешить ref S04, сравнить с checkpoint_oid preview и зафиксировать дерево A. Собрать B из того же нормализованного набора путей. Исключить Git-метаданные, служебный lock и пути вне выданного scope. Проверить дробление путей по компонентам.
2. Получить неизменяемый план из прочитанных A/B, сохранить canonical plan digest и конкретный stamp B. План содержит записи обычных файлов и symlink, а также удаления. Файлы, не включённые в согласованный scope, остаются вне списка.
3. Перед записью повторить проверки stamp, ref и допустимости конечных типов. При конфликте родительских компонентов отклонить план до первой записи. Обрабатывать адреса относительно открытого дескриптора worktree. Каждый родитель открывается как каталог без следования ссылкам. Листовую ссылку менять как объект. Windows и файловые системы без нужных примитивов получают typed отказ поддерживаемости до применения.
4. Удалять согласованные пути от глубоких к мелким. Записывать обычные файлы через временный sibling и атомарную замену, с mode из checkpoint. Новая ссылка создаётся из данных Git blob. Для перехода file↔directory работать только с запланированными путями и прекращать операцию при неожиданном непустом каталоге. Директории Git отдельно не хранит.
5. После применения перечитать только согласованное дерево, сверить target digest, HEAD и index digest. Git refs обычных веток и индекс не использовать как средство восстановления. Ошибка после первой записи сохраняет backup ref для S09.

**Ядро планирования.** Входы уже проверены как maps канонических относительных путей. Проверка родительских конфликтов и применение принадлежат S10.

```python
from dataclasses import dataclass
from typing import Literal

type Kind = Literal["file", "symlink"]


@dataclass(frozen=True, slots=True)
class _Entry:
    kind: Kind
    mode: int
    blob_digest: str


@dataclass(frozen=True, slots=True)
class _FilePlan:
    remove: tuple[str, ...]
    write: tuple[tuple[str, _Entry], ...]


def build_plan(current: dict[str, _Entry], target: dict[str, _Entry]) -> _FilePlan:
    removals = (
        path for path, entry in current.items()
        if path not in target or target[path].kind != entry.kind
    )
    writes = (
        (path, entry) for path, entry in target.items() if current.get(path) != entry
    )
    return _FilePlan(
        remove=tuple(sorted(removals, key=lambda path: (-path.count("/"), path))),
        write=tuple(sorted(writes)),
    )
```

Fixture S10 использует два scoped дерева A/B и отдельный временный sentinel. Проверить отказ при неверном родительском компоненте, замену конечной ссылочной записи без изменения sentinel и восстановление ссылки из checkpoint как ссылки. Проверить file↔directory с непустым посторонним каталогом, сохранение index/HEAD, отсутствие записи при stale stamp и сохранность страховочного снимка при контролируемом сбое. Эти проверки относятся к временному репозиторию, включая проверку принадлежности путей.

**Передача слоя.** У D09 приложить ревизию и MATCH с сохранённой концепцией. У P06 приложить PID до и после disconnect и код child после stop. У S09 приложить preview ID, результат проверки stamp, состояние до/после, recovery ref при отказе и единственный audit при успехе. Для G4 и G9 отдельный live прогон остаётся условием приёмки. [G4](04_TEST_DESIGN.md#g4) · [G9](04_TEST_DESIGN.md#g9)
