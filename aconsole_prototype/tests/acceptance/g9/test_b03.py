"""B03: open E2 one capability at a time for a confirmed session.

The first test runs a real E1 contour and reads it before any E2 factory is
called. The remaining tests use the real PtyManager for the process boundary
and counting factories for the other capabilities. They prove that only the
selected factory starts, that a repeated or concurrent activation shares one
live process, and that a failure between start and publication closes the
partial resource. Stop is idempotent and a failed stop keeps the handle for a
retry instead of starting a duplicate.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard, final, override

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.feature_lifecycle import FeatureHandle, FeatureLifecycle, FeatureName
from bootstrap.feature_registry import FeatureRegistry
from bootstrap.ingest_enums import FeatureState
from bootstrap.project_lifecycle import ProjectLifecycle
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyHandle, PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio

_TIMEOUT = 5.0
_ALL = tuple(FeatureName)
type _Sink = Callable[[bytes], None]


@dataclass
class _Factory:
    feature: FeatureName
    starts: int = 0
    stops: int = 0
    raise_after_start: bool = False
    wrong_feature: FeatureName | None = None

    async def start(self, session: WorkSession) -> FeatureHandle:
        self.starts += 1
        if self.raise_after_start:
            raise RuntimeError("injected start failure")
        feature = self.feature if self.wrong_feature is None else self.wrong_feature
        return FeatureHandle(session.session_id, feature, object())

    async def stop(self, session_id: str) -> None:
        del session_id
        self.stops += 1


@final
@dataclass
class _FlakyStopFactory(_Factory):
    failures: int = 1

    @override
    async def stop(self, session_id: str) -> None:
        self.stops += 1
        if self.failures:
            self.failures -= 1
            raise RuntimeError("injected stop failure")


class _PtyFactory:
    def __init__(self, manager: PtyManager, root: Path) -> None:
        self._manager: PtyManager = manager
        self._root: Path = root
        self.builds: int = 0
        self.stops: int = 0

    async def start(self, session: WorkSession) -> FeatureHandle:
        def build(sink: _Sink) -> PtySession:
            self.builds += 1
            return _pty(self._root, sink)

        handle = await self._manager.start(session.session_id, build)
        return FeatureHandle(session.session_id, FeatureName.PTY, handle)

    async def stop(self, session_id: str) -> None:
        self.stops += 1
        _ = await self._manager.stop(session_id)


class _LocalLauncher:
    async def launch(
        self,
        target: ExecutionTarget,
        argv: tuple[str, ...],
        *,
        stdio: ChildStdio,
        deadline: float,
    ) -> asyncio.subprocess.Process:
        async with asyncio.timeout_at(deadline):
            return await asyncio.create_subprocess_exec(
                *argv,
                cwd=target.worktree,
                stdin=stdio.stdin,
                stdout=stdio.stdout,
                stderr=stdio.stderr,
                start_new_session=True,
            )


def _factories(*names: FeatureName) -> dict[FeatureName, _Factory]:
    return {name: _Factory(name) for name in names}


def _session(tmp_path: Path, session_id: str = "ses-b03") -> WorkSession:
    return WorkSession(
        session_id=session_id,
        project_id="P",
        title="B03",
        worktree_path=str(tmp_path),
    )


@pytest.mark.thread_unsafe
def test_open_project_read_creates_no_cli_and_only_one_feature_starts(
    tmp_path: Path,
) -> None:
    asyncio.run(_project_read(tmp_path))


@pytest.mark.thread_unsafe
def test_repeat_and_stop_touch_only_the_selected_feature(tmp_path: Path) -> None:
    asyncio.run(_repeat(tmp_path))


@pytest.mark.thread_unsafe
def test_concurrent_repeat_keeps_one_live_pty(tmp_path: Path) -> None:
    asyncio.run(_one_pty(tmp_path))


@pytest.mark.thread_unsafe
def test_start_and_publish_failures_roll_back_before_publication(tmp_path: Path) -> None:
    asyncio.run(_rollback(tmp_path))


@pytest.mark.thread_unsafe
def test_failed_stop_keeps_the_handle_for_a_retry(tmp_path: Path) -> None:
    asyncio.run(_retry_stop(tmp_path))


@pytest.mark.thread_unsafe
def test_unregistered_invalid_and_archived_inputs_are_refused(tmp_path: Path) -> None:
    asyncio.run(_refusals(tmp_path))


async def _project_read(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    database = root / "state.db"
    runtime_dir = _runtime_dir(tmp_path)
    projects = ProjectLifecycle(ProjectDbRegistry(lambda _: database, runtime_dir))
    factories = _factories(*_ALL)
    statuses = FeatureRegistry()
    features = FeatureLifecycle(factories, registry=statuses)
    session = _session(root)
    try:
        resources = await projects.activate("P", Principal(project_id="P"))
        assert _scalar(resources, "SELECT 1") == 1
        assert features.active_features(session.session_id) == ()
        assert all(factory.starts == 0 for factory in factories.values())
        assert all(statuses.status(name.value).state is FeatureState.STOPPED for name in _ALL)

        handle = await features.activate(session, FeatureName.PTY)

        assert handle.session_id == session.session_id
        assert handle.feature is FeatureName.PTY
        assert factories[FeatureName.PTY].starts == 1
        assert all(
            factory.starts == 0
            for name, factory in factories.items()
            if name is not FeatureName.PTY
        )
        assert statuses.status(FeatureName.PTY.value).state is FeatureState.READY
        assert features.active_features(session.session_id) == (FeatureName.PTY,)
        assert features.is_active(session.session_id, FeatureName.PTY)
    finally:
        await features.stop_session(session.session_id)
        await projects.deactivate("P")
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _repeat(tmp_path: Path) -> None:
    factories = _factories(*_ALL)
    features = FeatureLifecycle(factories, registry=FeatureRegistry())
    session = _session(tmp_path)

    first = await features.activate(session, "claude")
    second = await features.activate(session, FeatureName.CLAUDE)

    assert first is second
    assert factories[FeatureName.CLAUDE].starts == 1
    assert all(
        factory.starts == 0 for name, factory in factories.items() if name is not FeatureName.CLAUDE
    )
    assert features.active_features(session.session_id) == (FeatureName.CLAUDE,)

    _ = await features.activate(session, FeatureName.MCP)
    assert factories[FeatureName.MCP].starts == 1

    await features.stop(session.session_id, FeatureName.CLAUDE)
    assert factories[FeatureName.CLAUDE].stops == 1
    assert factories[FeatureName.MCP].stops == 0
    assert features.active_features(session.session_id) == (FeatureName.MCP,)

    await features.stop(session.session_id, FeatureName.CLAUDE)
    assert factories[FeatureName.CLAUDE].stops == 1

    await features.stop_session(session.session_id)
    assert factories[FeatureName.MCP].stops == 1
    assert features.active_features(session.session_id) == ()


async def _one_pty(tmp_path: Path) -> None:
    manager = PtyManager()
    pty = _PtyFactory(manager, tmp_path)
    mcp = _Factory(FeatureName.MCP)
    features = FeatureLifecycle(
        {FeatureName.PTY: pty, FeatureName.MCP: mcp},
        registry=FeatureRegistry(),
    )
    session = _session(tmp_path)
    child: asyncio.subprocess.Process | None = None
    try:
        first, second = await asyncio.gather(
            features.activate(session, FeatureName.PTY),
            features.activate(session, FeatureName.PTY),
        )
        assert first is second
        assert pty.builds == 1
        assert mcp.starts == 0
        handle = first.resource
        assert isinstance(handle, PtyHandle)
        live = manager.get_session(session.session_id, handle.pty_id)
        child = live.child
        assert child is not None
        assert child.pid == handle.pid
        assert child.returncode is None

        await features.stop(session.session_id, FeatureName.PTY)

        assert pty.stops == 1
        with pytest.raises(LookupError, match="PTY is unavailable"):
            _ = manager.get_session(session.session_id, handle.pty_id)
        assert child.returncode is not None
        assert await manager.stop(session.session_id) is None
    finally:
        _ = await manager.stop(session.session_id)


async def _rollback(tmp_path: Path) -> None:
    statuses = FeatureRegistry()
    raising = _Factory(FeatureName.CLAUDE, raise_after_start=True)
    wrong = _Factory(FeatureName.CODEX, wrong_feature=FeatureName.MCP)
    features = FeatureLifecycle(
        {FeatureName.CLAUDE: raising, FeatureName.CODEX: wrong},
        registry=statuses,
    )
    session = _session(tmp_path)

    with pytest.raises(RuntimeError, match="injected start failure"):
        _ = await features.activate(session, FeatureName.CLAUDE)

    assert raising.starts == 1
    assert raising.stops == 1
    assert not features.is_active(session.session_id, FeatureName.CLAUDE)
    assert features.active_features(session.session_id) == ()
    failed = statuses.status(FeatureName.CLAUDE.value)
    assert failed.state is FeatureState.UNAVAILABLE
    assert failed.reason == "claude_start_failed"

    with pytest.raises(AconsoleError) as caught:
        _ = await features.activate(session, FeatureName.CODEX)

    assert caught.value.code is ErrorCode.INVALID_PARAMS
    assert caught.value.details["check"] == "feature_handle"
    assert wrong.starts == 1
    assert wrong.stops == 1
    assert not features.is_active(session.session_id, FeatureName.CODEX)
    mismatched = statuses.status(FeatureName.CODEX.value)
    assert mismatched.state is FeatureState.UNAVAILABLE
    assert mismatched.reason == "codex_start_failed"


async def _retry_stop(tmp_path: Path) -> None:
    factory = _FlakyStopFactory(FeatureName.PTY)
    features = FeatureLifecycle({FeatureName.PTY: factory}, registry=FeatureRegistry())
    session = _session(tmp_path)
    _ = await features.activate(session, FeatureName.PTY)

    with pytest.raises(RuntimeError, match="injected stop failure"):
        await features.stop(session.session_id, FeatureName.PTY)

    assert factory.stops == 1
    assert features.is_active(session.session_id, FeatureName.PTY)

    await features.stop(session.session_id, FeatureName.PTY)

    assert factory.stops == 2
    assert factory.starts == 1
    assert not features.is_active(session.session_id, FeatureName.PTY)


async def _refusals(tmp_path: Path) -> None:
    pty = _Factory(FeatureName.PTY)
    statuses = FeatureRegistry()
    features = FeatureLifecycle({FeatureName.PTY: pty}, registry=statuses)
    session = _session(tmp_path)

    with pytest.raises(AconsoleError) as unsupported:
        _ = await features.activate(session, FeatureName.MCP)

    assert unsupported.value.code is ErrorCode.POLICY_UNSUPPORTED
    assert unsupported.value.details["feature"] == "mcp"
    assert pty.starts == 0
    assert statuses.status("mcp").state is FeatureState.STOPPED

    with pytest.raises(AconsoleError) as unknown:
        _ = await features.activate(session, "e3")

    assert unknown.value.code is ErrorCode.INVALID_PARAMS
    assert unknown.value.details["check"] == "feature"
    assert pty.starts == 0

    blank = WorkSession(session_id="", project_id="P", title="B03", worktree_path=str(tmp_path))
    with pytest.raises(AconsoleError) as invalid_session:
        _ = await features.activate(blank, FeatureName.PTY)

    assert invalid_session.value.code is ErrorCode.INVALID_PARAMS
    assert invalid_session.value.details["check"] == "session"

    archived = _session(tmp_path, "ses-b03-archived")
    archived.archive()
    with pytest.raises(AconsoleError) as invalid_state:
        _ = await features.activate(archived, FeatureName.PTY)

    assert invalid_state.value.code is ErrorCode.NODE_TRANSITION_INVALID
    assert pty.starts == 0

    await features.stop(session.session_id, FeatureName.PTY)
    assert pty.stops == 0


def _pty(root: Path, sink: _Sink) -> PtySession:
    target = build_target("agent", root, runtime_mounts=(), allowed_programs=frozenset())
    spec = IsolatedPtyLaunch(
        _LocalLauncher(),
        target,
        (sys.executable, "-c", "import time; time.sleep(30)"),
        asyncio.get_running_loop().time() + _TIMEOUT,
    )
    return PtySession(spec, sink)


def _runtime_dir(tmp_path: Path) -> Path:
    shared_memory = Path("/dev/shm")
    if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
        return Path(tempfile.mkdtemp(prefix="aconsole-b03-", dir=shared_memory))
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    return runtime


def _scalar(resources: ProjectResources, sql: str) -> int:
    with resources.read_pool.connection() as connection:
        cursor = connection.execute(sql)
        try:
            raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
        finally:
            cursor.close()
    if not _is_row(raw) or len(raw) != 1 or not isinstance(raw[0], int):
        raise AssertionError(f"expected one integer from {sql!r}")
    return raw[0]


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)


__all__ = []
