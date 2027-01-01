"""S05: verify commit A from a dirty worktree, in a checkout that is removed."""

from __future__ import annotations

import asyncio
import os
import subprocess
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.interfaces.outbound.ci_profile_runner_protocol import (
    VerifiedCiProfile,
    VerifiedCiStage,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.runtime.execution_target import ExecutionTarget, build_target
from infrastructure.runtime.process_wait import ProcessResult
from infrastructure.security.independent_gate_verifier import GateRunResult, IndependentGateVerifier

type VerificationProfile = Callable[[Path], Awaitable[tuple[int, str]]]

_COMMITTED = "committed-A"
_DIRTY = "dirty-B"
_KIND = "verifier"
_MARKER = "marker.txt"
_HOME = "/aconsole/fixture/agent-home"
_LIMIT = 30.0


@dataclass(frozen=True, slots=True)
class _Profile:
    version: int = 1
    fail_fast: bool = True
    stages: tuple[VerifiedCiStage, ...] = ()


@dataclass(frozen=True, slots=True)
class _Tree:
    repo: Path
    scratch: Path
    home: Path
    oid: str
    head: bytes
    ref: bytes
    index: bytes
    marker: str


def test_gate_reads_the_commit_and_leaves_the_dirty_tree(tmp_path: Path) -> None:
    asyncio.run(_reads_commit(tmp_path))


def test_deadline_stops_the_gate_and_removes_the_checkout(tmp_path: Path) -> None:
    asyncio.run(_stops_at_deadline(tmp_path))


def test_failed_profile_keeps_the_verified_oid(tmp_path: Path) -> None:
    asyncio.run(_failed_profile(tmp_path))


def test_preparation_failure_does_not_start_the_gate(tmp_path: Path) -> None:
    asyncio.run(_preparation_failure(tmp_path))


def test_rejected_verifier_environment_does_not_start_the_gate(tmp_path: Path) -> None:
    asyncio.run(_rejected_environment(tmp_path))


async def _reads_commit(tmp_path: Path) -> None:
    tree = _prepare(tmp_path)
    seen: list[Path] = []

    async def gate(checkout: Path) -> tuple[int, str]:
        seen.append(checkout)
        return 0, (checkout / _MARKER).read_text(encoding="utf-8")

    result = await asyncio.wait_for(_verify(tree, gate), _LIMIT)
    assert seen == [seen[0]]
    checkout = seen[0]
    assert result.verified_oid == tree.oid
    assert result.verdict == "passed"
    assert result.exit_code == 0
    assert result.log == _COMMITTED
    assert _DIRTY not in result.log
    assert checkout.resolve() != tree.repo
    assert tree.repo not in checkout.resolve().parents
    assert not checkout.exists()
    assert list(tree.scratch.iterdir()) == []
    _assert_unchanged(tree)


async def _stops_at_deadline(tmp_path: Path) -> None:
    tree = _prepare(tmp_path)
    started = asyncio.Event()
    cancelled = asyncio.Event()
    finished = False
    seen: list[Path] = []

    async def gate(checkout: Path) -> tuple[int, str]:
        nonlocal finished
        seen.append(checkout)
        _ = started.set()
        try:
            _ = await asyncio.Event().wait()
        except asyncio.CancelledError:
            _ = cancelled.set()
            raise
        finished = True
        return 0, "finished"

    result = await asyncio.wait_for(
        _verify(tree, gate, deadline=asyncio.get_running_loop().time() + 1.5),
        _LIMIT,
    )
    assert started.is_set()
    assert cancelled.is_set()
    assert finished is False
    assert seen == [seen[0]]
    assert result.verified_oid == tree.oid
    assert result.verdict == "timeout"
    assert result.exit_code == 124
    assert result.log != ""
    assert not seen[0].exists()
    assert list(tree.scratch.iterdir()) == []
    _assert_unchanged(tree)


async def _failed_profile(tmp_path: Path) -> None:
    tree = _prepare(tmp_path)
    seen: list[Path] = []

    async def gate(checkout: Path) -> tuple[int, str]:
        seen.append(checkout)
        text = (checkout / _MARKER).read_text(encoding="utf-8")
        return 3, text

    result = await asyncio.wait_for(_verify(tree, gate), _LIMIT)
    assert result.verified_oid == tree.oid
    assert result.verdict == "failed"
    assert result.exit_code == 3
    assert result.log == _COMMITTED
    assert seen == [seen[0]]
    assert not seen[0].exists()
    assert list(tree.scratch.iterdir()) == []
    _assert_unchanged(tree)


async def _preparation_failure(tmp_path: Path) -> None:
    tree = _prepare(tmp_path)
    calls = 0

    async def gate(checkout: Path) -> tuple[int, str]:
        nonlocal calls
        calls += 1
        return 0, (checkout / _MARKER).read_text(encoding="utf-8")

    for oid in ("HEAD", "A" * 40, "0" * 40):
        with pytest.raises(AconsoleError) as caught:
            _ = await asyncio.wait_for(_verify(tree, gate, checkout_oid=oid), _LIMIT)
        assert caught.value.code == ErrorCode.GIT_COMMAND_FAILED
        assert caught.value.category == ErrorCategory.INFRA
        assert calls == 0
        assert list(tree.scratch.iterdir()) == []
        _assert_unchanged(tree)


async def _rejected_environment(tmp_path: Path) -> None:
    tree = _prepare(tmp_path)
    calls = 0

    async def gate(checkout: Path) -> tuple[int, str]:
        nonlocal calls
        calls += 1
        return 0, (checkout / _MARKER).read_text(encoding="utf-8")

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            _verify(tree, gate, reject=True),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.ISOLATION_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert _HOME in caught.value.message
    assert calls == 0
    assert list(tree.scratch.iterdir()) == []
    _assert_unchanged(tree)


def _prepare(tmp_path: Path) -> _Tree:
    home = tmp_path / "home"
    repo = (tmp_path / "repo").resolve()
    scratch = tmp_path / "scratch"
    home.mkdir()
    repo.mkdir()
    scratch.mkdir()
    _ = _git(repo, home, "init", "-b", "main")
    _ = _git(repo, home, "config", "core.autocrlf", "false")
    marker = repo / _MARKER
    _ = marker.write_text(_COMMITTED, encoding="utf-8")
    _ = _git(repo, home, "add", _MARKER)
    _ = _git(repo, home, "commit", "-m", "A")
    oid = _git(repo, home, "rev-parse", "HEAD")
    hook = repo / ".git" / "hooks" / "post-checkout"
    sentinel = repo / ".git" / "hook-fired"
    _ = hook.write_text(
        "#!/bin/sh\nprintf '%s\\n' hooked >> " + _quote(sentinel) + "\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)
    _ = marker.write_text(_DIRTY, encoding="utf-8")
    return _Tree(
        repo=repo,
        scratch=scratch,
        home=home,
        oid=oid,
        head=(repo / ".git" / "HEAD").read_bytes(),
        ref=(repo / ".git" / "refs" / "heads" / "main").read_bytes(),
        index=(repo / ".git" / "index").read_bytes(),
        marker=_DIRTY,
    )


def _assert_unchanged(tree: _Tree) -> None:
    assert _git(tree.repo, tree.home, "rev-parse", "HEAD") == tree.oid
    assert (tree.repo / ".git" / "HEAD").read_bytes() == tree.head
    assert (tree.repo / ".git" / "refs" / "heads" / "main").read_bytes() == tree.ref
    assert (tree.repo / ".git" / "index").read_bytes() == tree.index
    assert (tree.repo / _MARKER).read_text(encoding="utf-8") == tree.marker
    assert tree.marker == _DIRTY
    assert not (tree.repo / ".git" / "hook-fired").exists()


def _verify(
    tree: _Tree,
    profile: VerificationProfile,
    *,
    checkout_oid: str | None = None,
    deadline: float | None = None,
    reject: bool = False,
) -> asyncio.Task[GateRunResult]:
    def target(checkout: Path) -> ExecutionTarget:
        if reject:
            raise AconsoleError(ErrorCode.ISOLATION_VIOLATION, ErrorCategory.SECURITY, _HOME)
        return build_target("verifier", checkout, runtime_mounts=(), allowed_programs=frozenset())

    verifier = IndependentGateVerifier(
        tree.repo, targets=target, runner=_Gate(profile, reject), scratch=tree.scratch
    )
    moment = asyncio.get_running_loop().time() + _LIMIT if deadline is None else deadline
    return asyncio.create_task(
        verifier.verify(
            _Profile(),
            checkout_oid=checkout_oid or tree.oid,
            deadline=moment,
        )
    )


class _Gate:
    def __init__(self, action: VerificationProfile, reject: bool) -> None:
        self._action: VerificationProfile = action
        self._reject: bool = reject

    async def run(
        self,
        profile: VerifiedCiProfile,
        target: ExecutionTarget,
        *,
        deadline: float,
    ) -> ProcessResult:
        assert profile.version == 1 and deadline > 0 and not self._reject
        code, log = await self._action(target.worktree)
        return ProcessResult(code, log.encode(), b"", False)


def _git(repo: Path, home: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_env(home),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _env(home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "LC_ALL": "C",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "AConsole",
        "GIT_AUTHOR_EMAIL": "aconsole@localhost",
        "GIT_COMMITTER_NAME": "AConsole",
        "GIT_COMMITTER_EMAIL": "aconsole@localhost",
    }


def _quote(path: Path) -> str:
    return "'" + str(path).replace("'", "'\\''") + "'"
