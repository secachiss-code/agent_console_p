"""B02: project activation publishes one E1 and unloads it in cleanup order.

The test uses two real state databases. Each project has a real PTY session
and the real D15 writer and read pool. ``deactivate(A)`` must stop admitting A,
release its E3 and E2 contours while the writer still accepts, and only then
drain A's writer and return its read connections. B stays usable throughout.
Reopening A publishes a new generation, and an already running B is never
disturbed by A's cleanup.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import TypeGuard

import pytest

from application.use_cases.read_app_snapshot import Principal
from bootstrap.project_lifecycle import ProjectLifecycle
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.persistence.project_db_registry import (
    ProjectDbRegistry,
    ProjectResources,
)
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import PtyHandle, PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.isolated_launcher import ChildStdio

type _Sink = Callable[[bytes], None]

_PROJECTS = ("A", "B")
_SESSION = {"A": "ses-b02-a", "B": "ses-b02-b"}
_TIMEOUT = 5.0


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


@pytest.mark.thread_unsafe
def test_switch_releases_a_before_reopening_and_keeps_b_responsive(
    tmp_path: Path,
) -> None:
    asyncio.run(_project_switch(tmp_path))


@pytest.mark.thread_unsafe
def test_a_foreign_principal_is_rejected_before_e1_is_opened(tmp_path: Path) -> None:
    asyncio.run(_foreign_principal(tmp_path))


async def _project_switch(tmp_path: Path) -> None:
    databases = _databases(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    registry = ProjectDbRegistry(databases.__getitem__, runtime_dir, read_pool_size=2)
    manager = PtyManager()
    handles: dict[str, PtyHandle] = {}
    events: list[tuple[str, str]] = []
    first: ProjectResources | None = None
    reopened: ProjectResources | None = None
    third: ProjectResources | None = None

    async def release_e3(project_id: str) -> None:
        events.append(("e3", project_id))
        resources = registry.get(project_id)
        assert resources is not None
        assert not resources.writer.stopped_accepting()
        _assert_pool_reads(resources)

    async def release_e2(project_id: str) -> None:
        events.append(("e2", project_id))
        resources = registry.get(project_id)
        assert resources is not None
        assert not resources.writer.stopped_accepting()
        code = await _stop_pty(manager, project_id, handles)
        assert code is not None

    lifecycle = ProjectLifecycle(
        registry,
        release_e3=release_e3,
        release_e2=release_e2,
    )
    try:
        # 1. Two projects exist; A is selected first and has its own PTY.
        first = await lifecycle.activate("A", Principal(project_id="A"))
        handles["A"] = await _start_pty(manager, tmp_path, "A")
        assert lifecycle.is_active("A")
        assert lifecycle.active_project_ids == ("A",)
        assert not first.writer.stopped_accepting()
        _assert_pool_reads(first)

        second = await lifecycle.activate("B", Principal(project_id="B"))
        handles["B"] = await _start_pty(manager, tmp_path, "B")
        assert second is not first
        assert lifecycle.active_project_ids == ("A", "B")
        assert registry.get("A") is first

        # 2. Switch to B and close A. The stop order is admission, E3, E2, E1.
        events.clear()
        await lifecycle.deactivate("A")
        assert events == [("e3", "A"), ("e2", "A")]
        assert not lifecycle.is_active("A")
        assert registry.get("A") is None
        assert first.writer.stopped_accepting()
        _assert_pool_closed(first)
        assert first.cache.get("closed") is None
        assert "A" not in handles

        # 3. B is still available after A's writer drained and pool returned.
        await _assert_writer_alive(second)
        _assert_pool_reads(second)
        assert manager.get_session(_SESSION["B"], handles["B"].pty_id).child is not None
        assert not second.writer.stopped_accepting()

        # 4. Open A and B together, then close A again. A new generation is
        # published on reopen, while B never loses its writer, pool, or PTY.
        reopened = await lifecycle.activate("A", Principal(project_id="A"))
        handles["A"] = await _start_pty(manager, tmp_path, "A")
        assert reopened is not first
        assert reopened.generation > first.generation
        assert lifecycle.active_project_ids == ("A", "B")
        await _assert_writer_alive(second)
        _assert_pool_reads(second)

        events.clear()
        await lifecycle.deactivate("A")
        assert events == [("e3", "A"), ("e2", "A")]
        assert reopened.writer.stopped_accepting()
        _assert_pool_closed(reopened)
        await _assert_writer_alive(second)
        _assert_pool_reads(second)
        assert manager.get_session(_SESSION["B"], handles["B"].pty_id).child is not None

        third = await lifecycle.activate("A", Principal(project_id="A"))
        handles["A"] = await _start_pty(manager, tmp_path, "A")
        assert third is not reopened
        assert third.generation > reopened.generation
        await _assert_writer_alive(third)
        _assert_pool_reads(third)
    finally:
        for project_id in _PROJECTS:
            await lifecycle.deactivate(project_id)
        for project_id in _PROJECTS:
            _ = await _stop_pty(manager, project_id, handles)
            await registry.close(project_id)
        for resources in (first, reopened, third):
            if resources is not None:
                assert resources.writer.stopped_accepting()
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _foreign_principal(tmp_path: Path) -> None:
    databases = _databases(tmp_path)
    runtime_dir = _runtime_dir(tmp_path)
    registry = ProjectDbRegistry(databases.__getitem__, runtime_dir)
    lifecycle = ProjectLifecycle(registry)
    try:
        with pytest.raises(AconsoleError) as caught:
            _ = await lifecycle.activate("B", Principal(project_id="A"))
        assert caught.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert caught.value.category == ErrorCategory.SECURITY
        assert registry.get("B") is None
        assert lifecycle.active_project_ids == ()

        with pytest.raises(AconsoleError) as invalid:
            _ = await lifecycle.activate("", Principal(project_id=""))
        assert invalid.value.code == ErrorCode.INVALID_PARAMS
    finally:
        await lifecycle.deactivate("B")
        shutil.rmtree(runtime_dir, ignore_errors=True)


async def _start_pty(manager: PtyManager, root: Path, project_id: str) -> PtyHandle:
    target = build_target(
        "agent",
        root,
        runtime_mounts=(),
        allowed_programs=frozenset(),
    )

    def build(sink: _Sink) -> PtySession:
        spec = IsolatedPtyLaunch(
            _LocalLauncher(),
            target,
            (sys.executable, "-c", "import time; time.sleep(30)"),
            asyncio.get_running_loop().time() + _TIMEOUT,
        )
        return PtySession(spec, sink)

    return await manager.start(_SESSION[project_id], build)


async def _stop_pty(
    manager: PtyManager,
    project_id: str,
    handles: dict[str, PtyHandle],
) -> int | None:
    handle = handles.pop(project_id, None)
    if handle is None:
        return None
    code = await asyncio.wait_for(manager.stop(_SESSION[project_id]), _TIMEOUT)
    with pytest.raises(LookupError, match="PTY is unavailable"):
        _ = manager.get_session(_SESSION[project_id], handle.pty_id)
    return code


def _databases(tmp_path: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    for project_id in _PROJECTS:
        root = tmp_path / f"project-{project_id}"
        root.mkdir()
        found[project_id] = root / "state.db"
    return found


def _runtime_dir(tmp_path: Path) -> Path:
    try:
        mounts = Path("/proc/mounts").read_text(encoding="utf-8").splitlines()
    except OSError:
        mounts = []
    for line in mounts:
        fields = line.split()
        if len(fields) < 3 or fields[2] != "tmpfs":
            continue
        shared_memory = Path(fields[1])
        if shared_memory.is_dir() and os.access(shared_memory, os.W_OK):
            try:
                return Path(tempfile.mkdtemp(prefix="aconsole-b02-", dir=shared_memory))
            except OSError:
                continue
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    return runtime


def _assert_pool_closed(resources: ProjectResources) -> None:
    with pytest.raises(RuntimeError, match="read pool is closed"):
        with resources.read_pool.connection():
            raise AssertionError("closed pool lent a connection")


def _assert_pool_reads(resources: ProjectResources) -> None:
    with resources.read_pool.connection() as connection:
        assert _scalar(connection, "SELECT 1") == 1
        assert _scalar(connection, "SELECT count(*) FROM sqlite_master") > 0


async def _assert_writer_alive(resources: ProjectResources) -> None:
    def ping(connection: sqlite3.Connection) -> int:
        return _scalar(connection, "SELECT 1")

    assert await asyncio.wait_for(resources.writer.submit(ping), timeout=_TIMEOUT) == 1
    assert not resources.writer.stopped_accepting()


def _scalar(connection: sqlite3.Connection, sql: str) -> int:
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
