"""P13: launch a checked profile and refuse before any PTY is allocated.

A live helper proves the selected argv runs in the session worktree. Fake
services prove that a missing runtime backend, an undeclared executable, an
unsupported profile, and a hook-required profile under an unavailable Ingest
never reach PtyManager.start or the PTY factory.
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import override

import pytest

from bootstrap.ingest_dto import FeatureStatus
from bootstrap.ingest_enums import INGEST_FEATURE, FeatureState, HookPolicy
from bootstrap.ingest_lifecycle import ensure_profile_can_launch
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from infrastructure.agents.agent_launcher import AgentLauncher
from infrastructure.agents.agent_profile_dto import AgentProfile
from infrastructure.pty.pty_launch_dto import IsolatedPtyLaunch
from infrastructure.pty.pty_manager import Factory, PtyHandle, PtyManager
from infrastructure.pty.pty_session import PtySession
from infrastructure.runtime.execution_target import ExecutionTarget
from infrastructure.runtime.isolated_launcher import ChildLauncher, ChildStdio
from infrastructure.runtime.runtime_profile import RuntimeProfile

_TIMEOUT = 3.0
_MARKER = b"ACONSOLE_P13_CWD="
type _Output = Callable[[bytes], None]
type _Env = tuple[tuple[str, str], ...]
type _Call = tuple[Path, tuple[str, ...], _Env]


@pytest.mark.thread_unsafe
def test_configured_helper_starts_in_the_session_worktree(tmp_path: Path) -> None:
    asyncio.run(_live_helper(tmp_path))


@pytest.mark.thread_unsafe
def test_undeclared_binary_is_refused_before_pty(tmp_path: Path) -> None:
    asyncio.run(_refuse_executable(tmp_path))


@pytest.mark.thread_unsafe
def test_missing_runtime_backend_is_refused_before_pty(tmp_path: Path) -> None:
    asyncio.run(_refuse_backend(tmp_path))


@pytest.mark.thread_unsafe
def test_capability_and_mode_gaps_are_refused_before_pty(tmp_path: Path) -> None:
    asyncio.run(_refuse_profile(tmp_path))


@pytest.mark.thread_unsafe
def test_hook_required_profile_without_ingest_is_refused_before_pty(
    tmp_path: Path,
) -> None:
    asyncio.run(_refuse_hooks(tmp_path))


async def _live_helper(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    manager = PtyManager()
    services = _LocalServices(runtime)
    launcher = AgentLauncher(manager, services, runtime)
    profile = AgentProfile(
        profile_id="helper",
        argv=(sys.executable, str(_helper(tmp_path))),
        capabilities=frozenset({"pty"}),
        required_capabilities=frozenset({"pty"}),
    )
    session, worktree = _session(tmp_path)
    deadline = asyncio.get_running_loop().time() + _TIMEOUT
    try:
        handle = await launcher.launch(profile, session, deadline=deadline)
        pty = manager.get_session(session.session_id, handle.pty_id)
        expected = _MARKER + os.fsencode(str(worktree))

        await _until(lambda: expected in pty.ring.snapshot())
        assert handle.pid > 0
        assert pty.child is not None
        assert pty.child.pid == handle.pid
        assert services.calls == [(worktree, profile.argv, ())]
        assert deadline == services.deadlines[0]
    finally:
        _ = await _shutdown(manager, session.session_id)


async def _refuse_executable(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    manager = _SpyManager()
    services = _RecordingServices()
    launcher = AgentLauncher(manager, services, runtime)
    profile = AgentProfile(profile_id="missing", argv=("/opt/aconsole/missing-agent",))
    session, _ = _session(tmp_path)

    with pytest.raises(AconsoleError) as caught:
        _ = await launcher.launch(
            profile,
            session,
            deadline=asyncio.get_running_loop().time() + _TIMEOUT,
        )
    _assert_refusal(caught.value, "executable")
    _assert_untouched(manager, services)


async def _refuse_backend(tmp_path: Path) -> None:
    missing = tmp_path / "missing-bwrap"
    runtime = _runtime(tmp_path, backend=missing)
    manager = _SpyManager()
    services = _RecordingServices()
    launcher = AgentLauncher(manager, services, runtime)
    profile = AgentProfile(profile_id="helper", argv=(sys.executable,))
    session, _ = _session(tmp_path)

    with pytest.raises(AconsoleError) as caught:
        _ = await launcher.launch(
            profile,
            session,
            deadline=asyncio.get_running_loop().time() + _TIMEOUT,
        )
    _assert_refusal(caught.value, "backend")
    _assert_untouched(manager, services)


async def _refuse_profile(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    manager = _SpyManager()
    services = _RecordingServices()
    launcher = AgentLauncher(manager, services, runtime)
    session, _ = _session(tmp_path)
    deadline = asyncio.get_running_loop().time() + _TIMEOUT
    missing_capability = AgentProfile(
        profile_id="capability",
        argv=(sys.executable,),
        required_capabilities=frozenset({"hooks"}),
    )
    unsupported_mode = AgentProfile(
        profile_id="mode",
        argv=(sys.executable,),
        mode="auto-allow",
        supported_modes=frozenset({"native"}),
    )

    with pytest.raises(AconsoleError) as first:
        _ = await launcher.launch(missing_capability, session, deadline=deadline)
    _assert_refusal(first.value, "capabilities")
    with pytest.raises(AconsoleError) as second:
        _ = await launcher.launch(unsupported_mode, session, deadline=deadline)
    _assert_refusal(second.value, "mode")
    _assert_untouched(manager, services)


async def _refuse_hooks(tmp_path: Path) -> None:
    runtime = _runtime(tmp_path)
    manager = _SpyManager()
    services = _RecordingServices()
    status = FeatureStatus(
        name=INGEST_FEATURE,
        state=FeatureState.UNAVAILABLE,
        reason="ingest_port_in_use",
        message="Ingest listener is busy",
    )

    def guard(profile: AgentProfile) -> None:
        ensure_profile_can_launch(profile, status=status)

    launcher = AgentLauncher(manager, services, runtime, guard=guard)
    profile = AgentProfile(
        profile_id="hooks",
        argv=(sys.executable,),
        hook_policy=HookPolicy.REQUIRED,
    )
    session, _ = _session(tmp_path)

    with pytest.raises(AconsoleError) as caught:
        _ = await launcher.launch(
            profile,
            session,
            deadline=asyncio.get_running_loop().time() + _TIMEOUT,
        )
    _assert_refusal(caught.value, "ingest")
    _assert_untouched(manager, services)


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


class _LocalServices:
    def __init__(self, runtime: RuntimeProfile) -> None:
        self._runtime: RuntimeProfile = runtime
        self._launcher: ChildLauncher = _LocalLauncher()
        self.calls: list[_Call] = []
        self.deadlines: list[float] = []

    def agent(
        self,
        worktree: Path,
        argv: tuple[str, ...],
        on_output: _Output,
        *,
        deadline: float,
        env: _Env = (),
    ) -> PtySession:
        self.calls.append((worktree, argv, env))
        self.deadlines.append(deadline)
        target = self._runtime.target("agent", worktree, env=env)
        return PtySession(IsolatedPtyLaunch(self._launcher, target, argv, deadline), on_output)


class _RecordingServices:
    def __init__(self) -> None:
        self.calls: list[_Call] = []

    def agent(
        self,
        worktree: Path,
        argv: tuple[str, ...],
        on_output: _Output,
        *,
        deadline: float,
        env: _Env = (),
    ) -> PtySession:
        _ = on_output
        self.calls.append((worktree, argv, env))
        raise AssertionError(f"PTY factory must not run ({deadline})")


class _SpyManager(PtyManager):
    def __init__(self) -> None:
        super().__init__()
        self.starts: int = 0

    @override
    async def start(self, session_id: str, build: Factory) -> PtyHandle:
        self.starts += 1
        raise AssertionError(f"PTY must not start for {session_id} ({build})")


def _runtime(
    tmp_path: Path,
    *,
    backend: Path | None = None,
    programs: frozenset[str] | None = None,
) -> RuntimeProfile:
    image = tmp_path / "runtime-image"
    image.mkdir(exist_ok=True)
    return RuntimeProfile(
        backend if backend is not None else Path(sys.executable),
        image,
        (),
        frozenset({sys.executable}) if programs is None else programs,
    )


def _session(tmp_path: Path) -> tuple[WorkSession, Path]:
    worktree = (tmp_path / "worktree").resolve()
    worktree.mkdir(exist_ok=True)
    session = WorkSession(
        session_id="ses_p13",
        project_id="prj_p13",
        title="P13",
        worktree_path=str(worktree),
    )
    return session, worktree


def _helper(tmp_path: Path) -> Path:
    body = (
        "import os\n"
        "import time\n"
        f"os.write(1, {_MARKER!r} + os.fsencode(os.getcwd()) + b'\\n')\n"
        "time.sleep(30)\n"
    )
    path = tmp_path / "agent_helper.py"
    _ = path.write_text(body, encoding="ascii")
    return path


def _assert_refusal(error: AconsoleError, check: str) -> None:
    assert error.code is ErrorCode.POLICY_UNSUPPORTED
    assert error.details.get("check") == check


def _assert_untouched(manager: _SpyManager, services: _RecordingServices | _LocalServices) -> None:
    assert manager.starts == 0
    assert services.calls == []


async def _until(predicate: Callable[[], bool], timeout: float = _TIMEOUT) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.005)


async def _shutdown(manager: PtyManager, session_id: str) -> int | None:
    try:
        return await asyncio.wait_for(manager.stop(session_id), _TIMEOUT)
    except Exception:
        return None
