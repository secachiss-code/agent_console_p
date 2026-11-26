# Изоляция запуска и независимая верификация

PTY, Analysis и Verifier используют одну границу исполнения. Конфигурация хоста определяет допустимое, backend применяет политику ОС, доверенный helper внутри подготовленной среды сообщает наблюдение, затем получает решение. Полезный argv запускается только после разрешения. Наблюдение передаётся по отдельному управляющему каналу. Живой тест проверяет ту же цепочку, что и продуктовый вызов.

```mermaid
sequenceDiagram
    participant A as PTY · CI · Verifier
    participant L as IsolatedLauncher
    participant B as bubblewrap
    participant H as Доверенный helper
    participant P as Полезная команда
    A->>L: типизированный target, argv, stdio, deadline
    L->>B: план запуска и утверждённые fd
    B->>H: запуск в новых namespaces
    H->>L: наблюдение ядра и своего окружения
    L->>L: проверка политики
    L->>H: разрешение продолжить
    H->>P: execve с точным argv и env
```

Первый Linux-профиль использует bubblewrap с обязательными user/mount/PID/IPC/UTS/net namespaces. Для Analysis и Verifier дерево read-only, записи доступны в приватных `/tmp` и `/home/aconsole`. Agent получает собственный worktree с записью. Сеть по умолчанию изолирована для всех трёх типов. Agent с требованием сети получает `POLICY_UNSUPPORTED` до открытия PTY, пока его профиль не связан с поддерживаемой явной сетевой политикой. Живой runner предоставляет bubblewrap, доверенный образ toolchain и helper. [Документация bubblewrap](https://github.com/containers/bubblewrap/blob/main/bwrap.xml)

Пути к файлам даны от `aconsole_prototype/`. Связи и порядок приведены в [реестре L1](README.md#реестр-l1).

## R13

**Сформировать политику execution target.** Связь с S01. Цель — `src/infrastructure/runtime/execution_target.py`. Composition root даёт абсолютный worktree, проверенные источники runtime, реестр гостевых инструментов и разрешённые env пары. Runtime image находится вне деревьев проектов и пользовательских конфигов. Проектная конфигурация выбирает разрешённый профиль, mount и env задаёт доверенный конфиг.

```python
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

type TargetKind = Literal["agent", "analysis", "verifier"]
type Access = Literal["ro", "rw"]


@dataclass(frozen=True, slots=True)
class _MountSpec:
    source: Path
    destination: str
    access: Access


MountSpec = _MountSpec


@dataclass(frozen=True, slots=True)
class ExecutionTarget:
    kind: TargetKind
    worktree: Path
    bind_mounts: tuple[MountSpec, ...]
    env: tuple[tuple[str, str], ...]
    cwd: str
    allowed_programs: frozenset[str]
    private_network: bool


def build_target(
    kind: TargetKind, worktree: Path, *,
    runtime_mounts: tuple[MountSpec, ...],
    allowed_programs: frozenset[str],
    profile_env: tuple[tuple[str, str], ...] = (),
) -> ExecutionTarget:
    root = worktree.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("worktree must be a directory")
    access: Access = "rw" if kind == "agent" else "ro"
    defaults = {"HOME": "/home/aconsole", "PATH": "/usr/bin", "LC_ALL": "C"}
    env = _merge_allowed_env(kind, defaults, profile_env)
    mounts = (*runtime_mounts, MountSpec(root, "/work", access))
    _validate_mounts(mounts)
    return ExecutionTarget(
        kind, root, mounts, tuple(sorted(env.items())), "/work", allowed_programs, True,
    )
```

`_merge_allowed_env(kind, defaults, profile_env) -> dict[str, str]` разрешает фиксированные ключи target. Для Analysis/Verifier профильные значения отсутствуют. Для Agent допустимые ключи приходят через P14 и проверяются повторно. Нельзя использовать пустые имена, NUL, `=` в имени или подменить HOME/PATH. `_validate_mounts(tuple[MountSpec, ...]) -> None` проверяет абсолютные утверждённые guest точки, конфликтующие и вложенные destinations. Разрешённые вложения задаются конкретным runtime layout. Mount-права runtime — RO. /dev, /proc, /tmp синтетические и объявляются backend. Executable резолвится через реестр гостевых путей.

**Контракт теста** — `tests/acceptance/g4/test_s01.py`. Один worktree даёт RO двум проверяющим профилям и RW агенту. Искусственные host env и соседний worktree не входят в декларацию. Конфликт destinations, некорректный env и неподдерживаемая политика сети отклоняются.

## R14

**Сверить фактические свойства среды с политикой.** Связь с S02. Цель — `src/infrastructure/security/fail_closed_inspector.py`. Добавить production-вход `inspect_effective`. Текущий `inspect` остаётся для совместимости старой policy fixture до миграции вызывающих путей. Требуются все обязательные mount points, точные права, env, cwd и приватный network namespace.

```python
from dataclasses import dataclass
from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class _MountFact:
    destination: str
    fs_type: str
    read_only: bool
    identity: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _EffectiveEnvironment:
    mounts: tuple[_MountFact, ...]
    env: tuple[tuple[str, str], ...]
    network_namespace: tuple[int, int]
    cwd: str


@dataclass(frozen=True, slots=True)
class _MountPermit:
    read_only: bool
    filesystems: frozenset[str]
    identity: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _EffectiveExpectation:
    mounts: Mapping[str, _MountPermit]
    env: tuple[tuple[str, str], ...]
    cwd: str
    parent_network_namespace: tuple[int, int]


MountFact = _MountFact
EffectiveEnvironment = _EffectiveEnvironment
MountPermit = _MountPermit
EffectiveExpectation = _EffectiveExpectation


def inspect_effective(
    expected: EffectiveExpectation, actual: EffectiveEnvironment,
) -> None:
    mounts = _unique_destinations(actual.mounts)
    if mounts.keys() != expected.mounts.keys():
        _fail("Effective mount set differs from target policy")
    for destination, permit in expected.mounts.items():
        found = mounts[destination]
        if (
            found.read_only != permit.read_only
            or found.fs_type not in permit.filesystems
            or (permit.identity is not None and found.identity != permit.identity)
        ):
            _fail("Effective mount properties differ from target policy")
    if actual.env != expected.env or actual.cwd != expected.cwd:
        _fail("Effective environment differs from target policy")
    if actual.network_namespace == expected.parent_network_namespace:
        _fail("Private network namespace is required")
```

`_unique_destinations(tuple[MountFact, ...]) -> dict[str, MountFact]` отклоняет дубликаты и некорректные точки. Перечень синтетических root/proc/dev/tmpfs mount points определяется версией runtime image и проверенной конфигурацией backend. Identity bind-связи берётся от закреплённого source fd. Неполный факт отклоняется. Отчёт содержит код расхождения и безопасную метку, без значений env.

**Контракт теста** — `tests/acceptance/g4/test_s02.py`. Совпадение допускается. Отсутствующий/лишний mount, дубликат, RO→RW, другой inode, неверные env/cwd, совпадающий net namespace и неполное наблюдение дают `ISOLATION_VIOLATION` и ноль dispatch.

## R15

**Собрать команду backend из доверенной политики.** Связь с S01/S02. Цель — `src/infrastructure/runtime/bwrap_plan.py`. Связать ExecutionTarget с абсолютным путём изолятора, закреплёнными source fds и доверенным helper из runtime image. Source fds открываются на корнях на время подготовки и закрываются по завершении launcher. Расхождения identity, вложенной ФС или конфигурации блокируют подготовку.

```python
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class _BoundMount:
    spec: MountSpec
    source_fd: int
    identity: tuple[int, int]


BoundMount = _BoundMount


@dataclass(frozen=True, slots=True)
class BwrapPlan:
    launcher_argv: tuple[str, ...]
    pass_fds: tuple[int, ...]
    expectation: EffectiveExpectation


def launcher_argv(
    binary: Path, target: ExecutionTarget, mounts: tuple[BoundMount, ...], *,
    control_fd: int,
) -> tuple[str, ...]:
    args = [
        str(binary), "--unshare-user", "--unshare-pid", "--unshare-ipc",
        "--unshare-uts", "--unshare-net", "--disable-userns",
        "--die-with-parent", "--cap-drop", "ALL", "--clearenv",
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--tmpfs", "/home/aconsole", "--chdir", target.cwd,
    ]
    for mount in mounts:
        flag = "--ro-bind-fd" if mount.spec.access == "ro" else "--bind-fd"
        args.extend((flag, str(mount.source_fd), mount.spec.destination))
    args.extend(("--", "/usr/bin/python3", "-I", "-S",
                 "/opt/aconsole/isolated_helper.py", str(control_fd)))
    return tuple(args)
```

Гостевые каталоги создаются в порядке родителей и детей по runtime manifest. Отсутствующая обязательная опция, неподтверждённый backend или невозможность передать управляющий fd означают отказ. Способ передачи fd требуется проверить на выбранной версии bubblewrap живым тестом до релизной приёмки. Wrapper получает фиксированное окружение. Полезные argv/env идут отдельным каналом. Набор живых fd перед exec ограничивается stdin/stdout/stderr и служебными fd, которые закрывает helper.

**Контракт теста** — `tests/unit/runtime/test_bwrap_plan.py`. Точные guest destinations, read-only flags, фиксированные namespaces и отсутствие host env. Вложенные mounts и неподдерживаемая опция дают отказ. Закрытие setup освобождает fd. Аргументы payload не входят в строки опций backend.

## R16

**Измерить среду до исполнения полезной команды.** Связь с S02. Цель — `src/infrastructure/runtime/isolated_helper.py`. Поставляется в доверенном образе. Использует только stdlib. Читает строго типизированный LaunchPayload и строит наблюдение из kernel mount table, inode сетевого namespace, cwd и effective env. До подтверждения выполняются только подготовка и измерения.

```python
import os
from pathlib import Path


def identity(path: Path) -> tuple[int, int]:
    info = path.stat()
    return (info.st_dev, info.st_ino)


def helper_main(control_fd: int) -> int:
    with ControlChannel(control_fd) as channel:
        payload = channel.read_payload()
        env = _validated_env(payload.env)
        os.environ.clear()
        os.environ.update(env)
        facts = read_mount_facts(Path("/proc/self/mountinfo"))
        channel.write_observation(
            facts, tuple(sorted(os.environ.items())),
            identity(Path("/proc/self/ns/net")), os.getcwd(),
        )
        if not channel.read_go():
            return 125
    _close_control_and_setup_fds()
    os.execve(payload.argv[0], payload.argv, env)
```

`LaunchPayload` содержит `argv: tuple[str, ...]`, `env: tuple[tuple[str, str], ...]`. ControlChannel передаёт три записи `payload → observation → go`, каждая с 4-байтной длиной в сетевом порядке и UTF-8 JSON ≤64 КиБ. `read_mount_facts(path: Path) -> tuple[MountFact, ...]` проверяет все строки и разделитель ` - `, разбирает kernel escapes, фиксирует режим per mount и identity. Локальный wire DTO `MountFact` задаёт те же четыре поля, что в R14, и объявляется средствами stdlib. Равенство wire shape проверяет общий fixture R17. Ошибка измерения, EOF, превышение размера или неверный тип прекращают запуск. Служебные fd закрываются перед exec. Диагностика helper содержит фиксированный код, исходные argv/env не копируются.

**Контракт теста** — `tests/unit/runtime/test_isolated_helper.py`. Прогнать fixture mountinfo с escape, RO и дубликатом, EOF, отказ по бюджету. Пока нет go, разрешённый fixture-executable не печатает маркер. После go маркер виден только в stdio.

## R17

**Разрешить запуск после проверки наблюдения.** Связь с S02, P03, I18, S05. Цель — `src/infrastructure/runtime/isolated_launcher.py`. Адаптер владеет setup, каналом и process handle. Политика известна до подготовки, а измерение проверяется до разрешения exec. Настоящий адаптер внедряется в composition root. Тест может внедрить порт.

```python
from asyncio.subprocess import Process
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class _ChildStdio:
    stdin: int
    stdout: int
    stderr: int


class _ChildLauncher(Protocol):
    async def launch(
        self, target: ExecutionTarget, argv: tuple[str, ...], *,
        stdio: _ChildStdio, deadline: float,
    ) -> Process: ...


ChildStdio = _ChildStdio
ChildLauncher = _ChildLauncher


async def launch(
    self, target: ExecutionTarget, argv: tuple[str, ...], *,
    stdio: ChildStdio, deadline: float,
) -> Process:
    self._validate_argv(target, argv)
    with self._prepare(target) as setup:
        process: Process | None = None
        try:
            async with asyncio.timeout_at(deadline):
                process = await self._spawn_backend(setup, stdio)
                await setup.channel.write_payload(argv, target.env)
                observed = await setup.channel.read_observation()
                inspect_effective(setup.plan.expectation, observed)
                await setup.channel.allow_exec()
            return process
        except BaseException:
            if process is not None:
                await terminate_and_reap(process)
            raise
```

`_spawn_backend(setup: LaunchSetup, stdio: ChildStdio) -> Process` вызывает системный subprocess только с backend argv, фиксированным env, `start_new_session=True` и утверждённым `pass_fds`. Закрывает дочерний конец канала у родителя. При отмене в момент создания process setup удерживает spawn task до получения handle и затем выполняет reap. Для PIPE непрерывный дренаж с cap доступен и на отказе handshake. Канал закрывается на всех исходах, размер и shape сообщений проверяются до преобразования в EffectiveEnvironment. Недоступный backend даёт `POLICY_UNSUPPORTED`, несовпадение наблюдения — `ISOLATION_VIOLATION`, исчерпанный deadline — `TimeoutError`.

**Контракт теста** — `tests/acceptance/g4/test_sandbox_launch.py`. Fake проверяет mismatch, EOF, зависание до go и отмену spawn. Полезный процесс не стартует, wrapper завершён, fd закрыты. Живой Linux fixture с доверенным runtime подтверждает cwd, RW только для Agent в его worktree, RO для проверяющих target, отсутствие sentinel env и недоступность специально подготовленного файла вне утверждённых mounts. Для сети helper сообщает иной net namespace, отсутствие внешнего маршрута и недоступность синтетической локальной точки хоста. Fixture не использует внешние сервисы. Недоступный backend подтверждает fail-closed, а результат live gate остаётся неполным.

## R23

**Описать типизированный запрос запуска PTY.** Связь с P03. Цель — `src/infrastructure/pty/pty_launch_dto.py`. Новый DTO сосуществует с текущим до переключения функции запуска и сессии. Контракт несёт только целевую политику, запуск и срок handshake.

```python
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class IsolatedPtyLaunch:
    launcher: ChildLauncher
    target: ExecutionTarget
    argv: tuple[str, ...]
    deadline: float
```

Типы берутся из R13/R17. `target.kind` должен быть agent. После R24 production-конструктор PTY не принимает caller-supplied observed environment.

**Контракт теста** — `tests/unit/runtime/test_pty_launch_contract.py`. DTO имеет четыре указанных поля, соответствует ChildLauncher. После интеграции проверяется публичный вход сессии.

## R18

**Открывать PTY через изолятор.** Связь с P03 и P13. Цель — `src/infrastructure/pty/pty_process.py`. Добавить новый вход, удалить `_spawn_child` и implicit fallback к host. Переходный старый вход оставляет только явно внедрённую функцию текущих тестов, а без неё отказывает до открытия fd. R24 переключает вызывающий код, R32 удаляет переходный путь.

```python
async def open_isolated_master(
    spec: IsolatedPtyLaunch, *, open_pair: Callable[[], tuple[int, int]] | None = None,
) -> tuple[int, asyncio.subprocess.Process]:
    if spec.target.kind != "agent":
        raise PtyError("PTY requires an agent target")
    opener = pty.openpty if open_pair is None else open_pair
    master, slave = opener()
    try:
        os.set_blocking(master, False)
        process = await spec.launcher.launch(
            spec.target, spec.argv,
            stdio=ChildStdio(slave, slave, slave), deadline=spec.deadline,
        )
    except BaseException:
        close_fd(master)
        raise
    finally:
        close_fd(slave)
    return master, process
```

Availability известного backend проверяется при построении профиля до выделения fd. Ошибка поздней подготовки закрывает оба fd. Для интерактивного профиля проверить геометрию и signal/EOF в целевом runtime.

**Контракт теста** — `tests/acceptance/g9/test_p03.py`. Fake launcher проверяет точные stdio, отсутствие утечки fd при отказе и отмене. Live helper печатает маркер, получает корректный resize и завершается с EOF. Отсутствующий backend приводит к безопасному отказу и отсутствию маркера.

## R24

**Подключить изолированный launch к PtySession.** Связь с P03, P04, P05, P08 и P13. Цель — `src/infrastructure/pty/pty_session.py`. Конструктор принимает `IsolatedPtyLaunch` и callback, `start` больше не принимает spawn. Тест подменяет `ChildLauncher`. P13 затем собирает этот же spec из утверждённого каталога профиля.

```python
async def start(
    self, *, open_pair: Callable[[], tuple[int, int]] | None = None,
    write: Callable[[int, Buffer], int] | None = None,
) -> int:
    if self._proc is not None or self._released or self._starting:
        raise RuntimeError("PTY session was already started")
    self._starting = True
    try:
        return await self._start_isolated(open_pair, write)
    finally:
        self._starting = False


async def _start_isolated(
    self, open_pair: Callable[[], tuple[int, int]] | None,
    write: Callable[[int, Buffer], int] | None,
) -> int:
    master, process = await open_isolated_master(self._spec, open_pair=open_pair)
    if self._released:
        close_fd(master)
        await terminate_and_reap(process)
        raise PtyError("PTY stopped during launch")
    self._master_fd, self._proc = master, process
    self._done = asyncio.Event()
    if write is not None:
        self._write = write
    try:
        asyncio.get_running_loop().add_reader(master, self._on_readable)
    except BaseException:
        self.close()
        await terminate_and_reap(process)
        raise
    return process.pid
```

`_starting: bool` исключает второй start во время handshake. Существующий `close()` закрывает master и снимает watcher. E2 сохраняет process handle и ограниченно ждёт reap, применяя R25 при необходимости. Остановка во время handshake не публикует живой child.

**Контракт теста** — `tests/acceptance/g9/test_p{03,04,05,08,15}.py`. Сохранить raw output, input backpressure, geometry, EOF и нормализацию. Добавить конкурентные start/close, ошибку add_reader с reap и живой запуск через backend. Поддельный snapshot не служит доказательством изоляции.

## R25

**Завершать дочерний процесс по общему deadline.** Связь с I18, S05 и PTY. Цель — `src/infrastructure/runtime/process_wait.py`. Использовать общий collector после spawn в отдельной сессии. Deadline охватывает `proc.wait()` и EOF stdout/stderr. Отдельный ограниченный cleanup budget измеряется сверх основного дедлайна.

```python
import asyncio
from asyncio.subprocess import Process
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProcessResult:
    exit_code: int | None
    stdout: bytes
    stderr: bytes
    timed_out: bool


async def collect_process(
    process: Process, *, deadline: float, cap: int,
) -> ProcessResult:
    stdout, stderr = bytearray(), bytearray()
    try:
        async with asyncio.timeout_at(deadline):
            async with asyncio.TaskGroup() as group:
                _ = group.create_task(_read_into(process.stdout, stdout, cap))
                _ = group.create_task(_read_into(process.stderr, stderr, cap))
                waiter = group.create_task(process.wait())
        return ProcessResult(waiter.result(), bytes(stdout), bytes(stderr), False)
    except TimeoutError:
        await terminate_and_reap(process)
        return ProcessResult(None, bytes(stdout), bytes(stderr), True)
    except BaseException:
        await terminate_and_reap(process)
        raise
```

`_read_into(stream: asyncio.StreamReader | None, kept: bytearray, cap: int) -> None` читает кусками, сохраняет начало и дренирует поток после cap. `terminate_and_reap(process: Process) -> None` останавливает подтверждённую process group через TERM и KILL в пределах grace, ждёт exit и EOF. Сохранять владение группой до reap. Backend связывает процессы внутри PID namespace с lifetime его wrapper. Если главный процесс вышел, а потомок ещё держит pipe, collector всё равно обязан завершить lifecycle по deadline. При отмене readers одновременно начать дренаж с нулевым cap, пока ожидается reap, чтобы переполненный pipe не заблокировал `wait`. Повторная отмена не должна потерять cleanup handle. Для неё использовать cleanup owner/registry. Отсутствие подтверждённого reap даёт отдельную ошибку.

**Контракт теста** — `tests/unit/runtime/test_process_wait.py`. Успех, ненулевой exit, >cap вывод, timeout и cancel. Безопасная fixture держит pipe открытым после завершения первого процесса и проверяет ограниченный срок и отсутствие живого потомка.

## R19

**Запускать стадии CI внутри AnalysisTarget.** Связь с I18. Цель — `src/infrastructure/quality/analysis_profile_runner.py`. Сохранить ICiProfileRunner и формат отчёта. Конструктор получает `launcher: ChildLauncher` и `targets: Callable[[AnalysisTarget], ExecutionTarget]`. Resolver B04 собирает только target kind analysis. Поддерживаемый sandbox ID начинается с `bwrap_ro`. Инструмент разрешается в абсолютный утверждённый гостевой путь. Deadline один на профиль и все handshake.

```python
async def _run_one(
    self, stage: VerifiedCiStage, target: ExecutionTarget, deadline: float,
) -> CiStageResult:
    _require_analysis_stage(stage, target)
    argv = _resolve_stage_argv(stage, target)
    try:
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError
        process = await self._launcher.launch(
            target, argv,
            stdio=ChildStdio(
                asyncio.subprocess.DEVNULL, asyncio.subprocess.PIPE, asyncio.subprocess.PIPE,
            ),
            deadline=deadline,
        )
        result = await collect_process(process, deadline=deadline, cap=self.output_cap)
    except TimeoutError:
        return _stage(stage.name, CiRunStatus.TIMED_OUT, None, "", str(target.worktree))
    return self._report_stage(stage, target, result)
```

`_report_stage(stage: VerifiedCiStage, target: ExecutionTarget, result: ProcessResult) -> CiStageResult` сохраняет нормализацию вывода, cap и порядок fail-fast. Диагностический путь `/work/...` переводится в разрешённый относительный путь перед FindingParser. Сохранить типизированный отказ политики. Убрать наследование `os.environ`. Временные файлы инструмента живут в гостевом /tmp.

**Контракт теста** — `tests/acceptance/g8/test_i18.py`. Fake runner остаётся для use case, тест адаптера использует изолированный launcher. Live профиль подтверждает RO /work, private net, отсутствие искусственной host env, корректный guest path в findings и cleanup при timeout. Неподдерживаемая политика отклоняется до запуска.

## R20

**Материализовать точный OID с общим дедлайном.** Связь с S03/S05. Цель — `src/infrastructure/git/verification_git.py`. Отдельный модуль удерживает новый adapter в лимите 200 строк. Git executable и env берутся из доверенной конфигурации. Checkout читает commit и его объекты, создаёт только собственный checkout и собственную object database. Удаление старого синхронного входа запланировано в R37 после переключения R21.

```python
from pathlib import Path


async def checkout_exact(
    git: VerificationGit, repo: Path, oid: str, scratch: Path, *, deadline: float,
) -> tuple[str, Path]:
    if oid != oid.strip():
        fail_git("Verification requires an exact commit OID")
    oid = require_oid(oid)
    await git.confirm_commit(repo, oid, deadline=deadline)
    object_format = await git.object_format(repo, deadline=deadline)
    checkout = scratch / "checkout"
    await git.init_private(checkout, object_format, deadline=deadline)
    await git.pack_commit(repo, oid, checkout, deadline=deadline)
    await git.detach_exact(checkout, oid, deadline=deadline)
    observed = await git.head(checkout, deadline=deadline)
    if observed != oid:
        fail_git("Checkout HEAD does not match the requested OID")
    return observed, checkout
```

`VerificationGit` объявляет async методы показанных сигнатур. `object_format` возвращает `Literal["sha1", "sha256"]`, `head` возвращает str, остальные методы возвращают None. `confirm_commit` проверяет сам объект типа commit, отклоняет сокращённое имя, тег и ref. `init_private` создаёт репозиторий с пустым template и проверенным форматом. `pack_commit` передаёт точный OID через stdin в allowlisted Git pack-objects с revision walk, записывает self-contained pack в private checkout. `detach_exact` работает в scratch без hooks и submodules. Каждый шаг использует один deadline, абсолютный Git, ограниченный вывод и R25 cleanup. Сетевые transports и lazy fetch запрещены для этого пути. Cleanup scratch выполняет R21 после подтверждённого завершения Git.

**Контракт теста** — `tests/acceptance/g4/test_s05.py`. Разные данные в A, B, staging и dirty дереве, запрос A открывает A. Проверить локальный коммит без ref, неизвестный OID и отключённые alternates. Тормозящая Git fixture завершается по дедлайну плюс grace. Исходные refs, индекс и файлы совпадают с начальным снимком побайтно.

## R21

**Исполнить проверку точного коммита в VerifierTarget.** Связь с S05 и I15. Цель — `src/infrastructure/security/independent_gate_verifier.py`. Production принимает типизированный профиль, runner исполняет проверенный argv через R17/R25. Старый in-process callback остаётся только как тестовый адаптер при переходе. Один дедлайн охватывает checkout, подготовку, handshake и все стадии профиля. Различие между запрошенным и подтверждённым OID нужно для I15: успешная квитанция требует совпадения и passed.

```python
from dataclasses import dataclass
from typing import Literal, Protocol

type GateVerdict = Literal["passed", "failed", "timeout"]


@dataclass(frozen=True, slots=True)
class _GateRunResult:
    requested_oid: str
    verified_oid: str | None
    verdict: GateVerdict
    exit_code: int
    log: str


class _VerifierProfileRunner(Protocol):
    async def run(
        self, profile: VerifiedCiProfile, target: ExecutionTarget, *, deadline: float,
    ) -> ProcessResult: ...


GateRunResult = _GateRunResult
VerifierProfileRunner = _VerifierProfileRunner


async def verify(
    self, profile: VerifiedCiProfile, *, checkout_oid: str, deadline: float,
) -> GateRunResult:
    if checkout_oid != checkout_oid.strip():
        fail_git("Verification requires an exact commit OID")
    requested = require_oid(checkout_oid)
    verified: str | None = None
    async with self._new_scratch() as work:
        try:
            async with asyncio.timeout_at(deadline):
                verified, checkout = await checkout_exact(
                    self._git, self._repo, requested, work, deadline=deadline,
                )
                target = self._verifier_target(checkout)
                result = await self._runner.run(profile, target, deadline=deadline)
        except TimeoutError:
            return GateRunResult(requested, verified, "timeout", 124, "deadline exceeded")
        if result.timed_out:
            return GateRunResult(requested, verified, "timeout", 124, "deadline exceeded")
        code = result.exit_code if result.exit_code is not None else 1
        verdict: GateVerdict = "passed" if code == 0 else "failed"
        return GateRunResult(requested, verified, verdict, code, _verification_log(result))
```

`_verifier_target(checkout: Path) -> ExecutionTarget` закрепляет RO scratch, без доступа к исходному live worktree. `_new_scratch() -> AbstractAsyncContextManager[Path]` создаёт уникальный приватный каталог и удаляет его после завершения процессов, включая отмену. Удаление объёмного scratch вынести в worker и дождаться завершения. Ошибка cleanup остаётся видимой. В тесте фиксировать, что до подтверждения HEAD внешнему потребителю не передаётся tested OID. Текущих production callers GateRunResult в снимке нет. I15 адаптирует поля в своей карточке. Если до интеграции появится текущий caller, проверить совместимость и зарегистрировать его вершину явно.

**Контракт теста** — `tests/acceptance/g4/test_s05.py`. Реальный Git и безопасная команда в sandbox видят A при грязном B. После passed, failed, timeout на Git, timeout на стадии, отказа admission и cancel scratch удалён. Исходные HEAD/index/refs/dirty данные сохранены. До подтверждения checkout `verified_oid is None`, после подтверждения это A. I15 отдельно проверяет запрет квитанции для failed/timeout.

## R32

**Удалить переходный путь запуска PTY.** Связь с P03. Цель — `src/infrastructure/pty/pty_process.py`. После R24 удалить `Spawn`, `open_master` и старые импорты. Оставить новый публичный вход и существующий PTY I/O.

```python
async def open_isolated_master(
    spec: IsolatedPtyLaunch, *, open_pair: Callable[[], tuple[int, int]] | None = None,
) -> tuple[int, asyncio.subprocess.Process]: ...
```

**Контракт теста** — `tests/acceptance/g9/test_p03.py`. Все callers используют новый вход, загружается PtySession, smoke стартует с подставным или настоящим ChildLauncher и подтверждает cleanup.

## R33

**Удалить DTO переданного снимка из PTY.** Связь с P03. Цель — `src/infrastructure/pty/pty_launch_dto.py`. После R32 удалить `PtyLaunch` с legacy inspector/snapshot. Единственный DTO — контракт R23.

```python
@dataclass(frozen=True, slots=True)
class IsolatedPtyLaunch:
    launcher: ChildLauncher
    target: ExecutionTarget
    argv: tuple[str, ...]
    deadline: float
```

**Контракт теста** — `tests/unit/runtime/test_pty_launch_contract.py`. Публичный import и проверка типов PTY проходят. Конструктор сессии не принимает снимок, production наблюдение приходит через R17.

## R34

**Запускать стадии verifier через подтверждённый launcher.** Связь с S05/I15. Цель — `src/infrastructure/security/verifier_profile_runner.py`. Реализовать VerifierProfileRunner из R21 структурно. Для входа использовать VerifiedCiProfile и target с kind verifier. Все стадии исполняются в одном утверждённом checkout через отдельный изолированный процесс на стадию. Шаблон совместим с проверкой argv в R17. Политика fail-fast живёт у профиля. Из всех исходов timeout доминирует над failed, failed доминирует над passed.

```python
class IsolatedVerifierProfileRunner:
    def __init__(self, launcher: ChildLauncher, output_cap: int = 65_536) -> None:
        self._launcher: ChildLauncher = launcher
        self._output_cap: int = output_cap

    async def run(
        self, profile: VerifiedCiProfile, target: ExecutionTarget, *, deadline: float,
    ) -> ProcessResult:
        _check_profile(profile, target)
        output = bytearray()
        first_failure: int | None = None
        for stage in profile.stages:
            try:
                result = await self._run_stage(stage, target, deadline)
            except TimeoutError:
                return ProcessResult(None, bytes(output), b"", True)
            _append_bounded(output, result, self._output_cap)
            if result.timed_out:
                return ProcessResult(None, bytes(output), b"", True)
            if result.exit_code != 0:
                if first_failure is None:
                    first_failure = result.exit_code if result.exit_code is not None else 1
                if profile.fail_fast:
                    break
        return ProcessResult(first_failure or 0, bytes(output), b"", False)
```

`_check_profile(profile: VerifiedCiProfile, target: ExecutionTarget) -> None` отклоняет пустой профиль и target другого kind. `_run_stage(stage: VerifiedCiStage, target: ExecutionTarget, deadline: float) -> ProcessResult` следует входу R19 с launcher/stdin=DEVNULL/collect_process, независимо валидирует sandbox ID и берёт абсолютный executable из trusted mapping. `_append_bounded(out: bytearray, result: ProcessResult, cap: int) -> None` добавляет доступный остаток выбранной диагностической последовательности, не сериализует параметры запуска. R21 получает ограниченные байты и безопасно превращает их в UTF-8 для отчёта. Общее правило закрытия использует R25.

**Контракт теста** — `tests/unit/runtime/test_verifier_profile_runner.py`. Fake launcher фиксирует kind, cwd, stdin и точный deadline. Две успешные стадии, fail-fast после первой ошибки, non-fail-fast с поздним timeout, переполнение cap несколькими стадиями, неподходящий actor target и пустой профиль.

## R36

**Описать доверенный runtime профиль поставки.** Связь с S01/S02. Цель — `pack/isolated-runtime.toml`. Профиль устанавливается вместе с worker image в каталоге, недоступном для записи daemon user и проектам. В конфиге нет исходных credentials. CI runner принимает конкретную версию этого профиля, хэш toolchain образа, фактическую версию bubblewrap и путь к helper из поставки. Отсутствующее значение вызывает отказ до исполнения.

```toml
version = 1
backend = "bubblewrap"
required_features = ["userns", "pidns", "ipcns", "utsns", "netns",
                     "disable-userns", "bind-fd", "ro-bind-fd", "control-fd"]
guest_interpreter = "/usr/bin/python3"
guest_helper = "/opt/aconsole/isolated_helper.py"
guest_worktree = "/work"
guest_home = "/home/aconsole"
guest_scratch = "/tmp"
```

Deployment подставляет абсолютные host пути, проверяемый digest доверенного runtime image и явный реестр `tool_id → absolute guest path`. Профиль потребляется подготовкой R15. Контракт загрузки — `load_runtime(path: Path) -> RuntimeProfile`, где `RuntimeProfile` содержит `backend_binary: Path`, `image: Path`, `image_digest: str`, `features: frozenset[str]` и `tools: Mapping[str, str]`. Доверенный конфиг валидируется до открытия source fd. В release evidence включить фактические версии и проверку запуска из проверенного образа. Браузер и пользовательская конфигурация не выбирают путь manifest.

**Контракт теста** — `tests/unit/runtime/test_runtime_profile.py`. Fixture валидного manifest и набор отказов при missing feature, неправильном пути и digest. Живой профиль проходит handshake с helper из указанного runtime image. В ограниченной среде с недоступными namespace/probe возвращается fail-closed.

## R37

**Удалить синхронный checkout верификатора.** Связь с S05. Цель — `src/infrastructure/git/worktree_git.py`. После переключения R21 убрать `checkout_commit` и его приватные helpers `_checkout_git`, `_kill_group` и `_checkout_env`, если у них больше нет вызывающего кода. Убрать константы `_CHECKOUT_*` и неиспользуемые импорты. Публичные утилиты проверки OID и ошибок продолжают обслуживать оба Git адаптера.

```python
def require_oid(text: str) -> str: ...
def fail_git(message: str) -> NoReturn: ...
```

**Контракт теста** — `tests/acceptance/g4/test_s05.py` и `test_s04.py` на предоставленной fixture чекпоинта. S05 использует новый асинхронный checkout. Штатные Git операции чекпоинта продолжают работать с выделенным индексом.
