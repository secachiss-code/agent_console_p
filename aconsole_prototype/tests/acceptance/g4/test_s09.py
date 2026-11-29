"""S09: apply one confirmed checkpoint restore and keep one terminal audit."""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pytest

from application.interfaces.outbound.confirm_token_protocol import StoredConfirmToken
from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from application.use_cases.restore_checkpoint import (
    Actor,
    PreparedRestore,
    Preview,
    RestoreCheckpoint,
    Stamp,
    action_digest,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from infrastructure.git.checkpoint_engine import CheckpointEngine
from infrastructure.git.checkpoint_restore_adapter import (
    CheckpointRestoreAdapter,
    RestorePlan,
)

_NOW = 1_700_000_000_000
_CHECKPOINT_REF = "refs/aconsole/checkpoints/A"
_PROJECT = "prj-1"
_SESSION = "ses-1"
_TAB = "tab-1"
_TOKEN = "token-1"
_PREVIEW = "preview-1"
_LIMIT = 30.0


@dataclass(frozen=True, slots=True)
class _Clock:
    now_ms: int = _NOW

    def epoch_ms(self) -> int:
        return self.now_ms


@dataclass(frozen=True, slots=True)
class _CaptureEntry:
    kind: str
    content: bytes
    mode: int


@dataclass(slots=True)
class _Operation:
    operation_id: str
    project_id: str
    session_id: str
    digest: str
    status: str = "started"
    backup_ref: str | None = None
    failure: str | None = None


@dataclass(slots=True)
class _Repository:
    previews: dict[str, Preview] = field(default_factory=dict)
    operations: list[_Operation] = field(default_factory=list)
    fail_attach: bool = False
    fail_finish: bool = False

    def add(self, preview: Preview) -> None:
        self.previews[preview.preview_id] = preview

    async def get_for(self, actor: Actor, preview_id: str) -> Preview:
        del actor
        return self.previews[preview_id]

    async def begin(self, actor: Actor, preview: Preview, digest: str) -> str:
        operation_id = f"op-{len(self.operations) + 1}"
        self.operations.append(
            _Operation(operation_id, actor.project_id, actor.session_id, digest)
        )
        assert preview.preview_id in self.previews
        return operation_id

    async def attach_backup(self, operation_id: str, backup_ref: str) -> None:
        if self.fail_attach:
            raise RuntimeError("audit unavailable")
        _operation(self, operation_id).backup_ref = backup_ref

    async def finish(self, operation_id: str, *, failure: str | None) -> None:
        if self.fail_finish:
            raise RuntimeError("audit unavailable")
        operation = _operation(self, operation_id)
        operation.status = "succeeded" if failure is None else "failed"
        operation.failure = failure

    def successes(self) -> list[_Operation]:
        return [item for item in self.operations if item.status == "succeeded"]


class _Tokens:
    """Minimal thread-safe binding used by the real S06 use case."""

    def __init__(self, clock: _Clock) -> None:
        self._clock: _Clock = clock
        self._lock: threading.Lock = threading.Lock()
        self._rows: dict[str, StoredConfirmToken] = {}

    def record(
        self,
        token_id: str,
        session_id: str,
        action_digest: str,
        expires_at: int,
    ) -> None:
        with self._lock:
            self._rows[token_id] = StoredConfirmToken(
                token_id,
                session_id,
                action_digest,
                expires_at,
                None,
            )

    def load(self, token_id: str) -> StoredConfirmToken | None:
        with self._lock:
            return self._rows.get(token_id)

    def consume_once(
        self,
        token_id: str,
        action_digest: str,
        session_id: str,
        expires_at: int,
    ) -> int | None:
        with self._lock:
            row = self._rows.get(token_id)
            now = self._clock.epoch_ms()
            if (
                row is None
                or row.action_digest != action_digest
                or row.session_id != session_id
                or row.expires_at != expires_at
                or row.expires_at <= now
                or row.consumed_at is not None
            ):
                return None
            self._rows[token_id] = StoredConfirmToken(
                row.token_id,
                row.session_id,
                row.action_digest,
                row.expires_at,
                now,
            )
            return now

    def consumed(self, token_id: str) -> bool:
        row = self.load(token_id)
        assert row is not None
        return row.consumed_at is not None


class _Workspace(Protocol):
    async def prepare(self, preview: Preview) -> PreparedRestore: ...
    async def backup(self, expected: Stamp) -> str: ...
    async def apply_verified(self, plan: PreparedRestore) -> None: ...


class _Locks:
    def __init__(self, workspace: _Workspace, *, writer_tab: str = _TAB) -> None:
        self._workspace: _Workspace = workspace
        self._writer_tab: str = writer_tab
        self._lock: asyncio.Lock = asyncio.Lock()
        self.entries: int = 0

    @asynccontextmanager
    async def lock_writer(self, actor: Actor) -> AsyncGenerator[_Workspace]:
        if actor.tab_id != self._writer_tab:
            raise AconsoleError(
                code=ErrorCode.WORKTREE_BUSY,
                category=ErrorCategory.DOMAIN,
                message="Worktree writer lease is held by another tab",
            )
        async with self._lock:
            self.entries += 1
            yield self._workspace


class _FailingWorkspace:
    def __init__(self, inner: CheckpointRestoreAdapter, root: Path) -> None:
        self._inner: CheckpointRestoreAdapter = inner
        self._root: Path = root

    async def prepare(self, preview: Preview) -> RestorePlan:
        return await self._inner.prepare(preview)

    async def backup(self, expected: Stamp) -> str:
        return await self._inner.backup(expected)

    async def apply_verified(self, plan: PreparedRestore) -> None:
        assert isinstance(plan, RestorePlan)
        assert plan.write
        _ = (self._root / "keep.txt").write_bytes(b"partial")
        raise RuntimeError("controlled write failure")


@dataclass(slots=True)
class _Fixture:
    root: Path
    home: Path
    adapter: CheckpointRestoreAdapter
    repository: _Repository
    tokens: _Tokens
    clock: _Clock
    preview: Preview
    token_id: str
    use_case: RestoreCheckpoint
    head: bytes
    ref: bytes
    index: bytes
    capture: dict[str, _CaptureEntry]


def test_fresh_preview_b_restores_a_and_preserves_head_index(tmp_path: Path) -> None:
    asyncio.run(_restores_a(tmp_path))


async def _restores_a(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    result = await asyncio.wait_for(
        fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
        _LIMIT,
    )
    assert result.status == "succeeded"
    assert result.reason is None
    assert result.backup_ref is not None
    assert _git(fixture.root, fixture.home, "rev-parse", result.backup_ref)
    assert fixture.tokens.consumed(_TOKEN)
    assert _audit(fixture.repository) == [(result.operation_id, "succeeded", None)]
    assert len(fixture.repository.successes()) == 1

    assert (fixture.root / "keep.txt").read_bytes() == b"keep-A"
    assert not (fixture.root / "renamed.txt").exists()
    assert (fixture.root / "old" / "name.txt").read_bytes() == b"old-A"
    assert (fixture.root / "deleted.txt").read_bytes() == b"delete-A"
    assert not (fixture.root / "added").exists()
    assert not (fixture.root / "staged.txt").exists()
    _assert_git_unchanged(fixture)


@pytest.mark.parametrize("kind", ["staged", "unstaged"])
def test_change_after_preview_is_stale_before_consume(tmp_path: Path, kind: str) -> None:
    asyncio.run(_stale_after_preview(tmp_path, kind))


async def _stale_after_preview(tmp_path: Path, kind: str) -> None:
    fixture = _fixture(tmp_path)
    if kind == "staged":
        _ = (fixture.root / "keep.txt").write_bytes(b"staged-C")
        _ = _git(fixture.root, fixture.home, "add", "keep.txt")
    else:
        _ = (fixture.root / "keep.txt").write_bytes(b"unstaged-C")
    before = _capture(fixture.root)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.VALIDATION
    assert not fixture.tokens.consumed(_TOKEN)
    assert fixture.repository.operations == []
    assert _capture(fixture.root) == before
    assert not any(
        _ref_exists(fixture.root, fixture.home, ref)
        for ref in _backup_refs(fixture.root, fixture.home)
    )


def test_replay_is_rejected_and_concurrent_apply_has_one_success(tmp_path: Path) -> None:
    asyncio.run(_replay_and_race(tmp_path))


async def _replay_and_race(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    first, second = await asyncio.gather(
        fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
        fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
        return_exceptions=True,
    )
    outcomes = [first, second]
    succeeded = [item for item in outcomes if not isinstance(item, BaseException)]
    assert len(succeeded) == 1
    assert len(fixture.repository.successes()) == 1
    assert fixture.tokens.consumed(_TOKEN)

    # Put B back byte-for-byte, including the user index, and retry the token.
    _restore_capture(fixture.root, fixture.capture)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.CONFIRM_TOKEN_INVALID
    assert caught.value.category == ErrorCategory.SECURITY
    assert caught.value.details["reason"] == "reused"
    assert len(fixture.repository.successes()) == 1
    assert (fixture.root / "keep.txt").read_bytes() == b"keep-B"


def test_foreign_session_and_changed_checkpoint_are_rejected_before_consume(
    tmp_path: Path,
) -> None:
    asyncio.run(_scope_and_checkpoint(tmp_path))


async def _scope_and_checkpoint(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    foreign = _actor(session_id="ses-2", project_id=_PROJECT)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            fixture.use_case.execute(foreign, _PREVIEW, _TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.SCOPE_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert not fixture.tokens.consumed(_TOKEN)
    assert fixture.repository.operations == []

    changed = Preview(
        preview_id="preview-changed",
        project_id=_PROJECT,
        session_id=_SESSION,
        checkpoint_id="checkpoint-A",
        checkpoint_ref=_CHECKPOINT_REF,
        checkpoint_oid="0" * 40,
        expected=fixture.preview.expected,
        expires_at_ms=fixture.preview.expires_at_ms,
    )
    fixture.repository.add(changed)
    fixture.tokens.record(
        "token-changed",
        _SESSION,
        action_digest(changed),
        changed.expires_at_ms,
    )
    before = _capture(fixture.root)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            fixture.use_case.execute(_actor(), changed.preview_id, "token-changed"),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert not fixture.tokens.consumed("token-changed")
    assert fixture.repository.operations == []
    assert _capture(fixture.root) == before


def test_apply_failure_returns_backup_ref_and_no_success_audit(tmp_path: Path) -> None:
    asyncio.run(_apply_failure(tmp_path))


async def _apply_failure(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    failing = _FailingWorkspace(fixture.adapter, fixture.root)
    locks = _Locks(failing)
    use_case = RestoreCheckpoint(fixture.repository, locks, _confirm(fixture), fixture.clock)

    result = await asyncio.wait_for(
        use_case.execute(_actor(), _PREVIEW, _TOKEN),
        _LIMIT,
    )
    assert result.status == "failed"
    assert result.reason == "apply_failed"
    assert result.backup_ref is not None
    assert _git(fixture.root, fixture.home, "rev-parse", result.backup_ref)
    assert _audit(fixture.repository) == [(result.operation_id, "failed", "apply_failed")]
    assert fixture.repository.successes() == []
    assert (fixture.root / "keep.txt").read_bytes() == b"partial"
    assert fixture.tokens.consumed(_TOKEN)


def test_audit_failure_after_write_returns_outcome_unknown(tmp_path: Path) -> None:
    asyncio.run(_audit_failure(tmp_path))


async def _audit_failure(tmp_path: Path) -> None:
    fixture = _fixture(tmp_path)
    fixture.repository.fail_finish = True
    result = await asyncio.wait_for(
        fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
        _LIMIT,
    )
    assert result.status == "outcome_unknown"
    assert result.reason == "audit_failed"
    assert result.operation_id == "op-1"
    assert result.backup_ref is not None
    assert _git(fixture.root, fixture.home, "rev-parse", result.backup_ref)
    assert _audit(fixture.repository) == [("op-1", "started", None)]
    assert (fixture.root / "keep.txt").read_bytes() == b"keep-A"
    assert fixture.tokens.consumed(_TOKEN)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            fixture.use_case.execute(_actor(), _PREVIEW, _TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert len(fixture.repository.operations) == 1


def _fixture(tmp_path: Path) -> _Fixture:
    home = tmp_path / "home"
    root = (tmp_path / "repo").resolve()
    home.mkdir()
    root.mkdir()
    _ = _git(root, home, "init", "-b", "main")
    _ = _git(root, home, "config", "core.autocrlf", "false")
    (root / "old").mkdir()
    _ = (root / "keep.txt").write_bytes(b"keep-A")
    _ = (root / "old" / "name.txt").write_bytes(b"old-A")
    _ = (root / "deleted.txt").write_bytes(b"delete-A")
    _ = _git(root, home, "add", "-A")
    _ = _git(root, home, "commit", "-m", "A")

    checkpoint = CheckpointEngine().create_shadow_checkpoint(
        root,
        ref=_CHECKPOINT_REF,
    )
    head = (root / ".git" / "HEAD").read_bytes()
    ref = (root / ".git" / "refs" / "heads" / "main").read_bytes()

    _ = (root / "old" / "name.txt").rename(root / "renamed.txt")
    _ = (root / "deleted.txt").unlink()
    (root / "added").mkdir()
    _ = (root / "added" / "nested.txt").write_bytes(b"added-B")
    _ = (root / "keep.txt").write_bytes(b"keep-B")
    _ = (root / "staged.txt").write_bytes(b"staged-B")
    _ = _git(root, home, "add", "staged.txt")
    index = (root / ".git" / "index").read_bytes()
    capture = _capture(root)

    adapter = CheckpointRestoreAdapter(root)
    stamp = adapter.stamp()
    clock = _Clock()
    preview = Preview(
        preview_id=_PREVIEW,
        project_id=_PROJECT,
        session_id=_SESSION,
        checkpoint_id="checkpoint-A",
        checkpoint_ref=checkpoint.ref,
        checkpoint_oid=checkpoint.oid,
        expected=stamp,
        expires_at_ms=_NOW + 60_000,
    )
    tokens = _Tokens(clock)
    tokens.record(_TOKEN, _SESSION, action_digest(preview), preview.expires_at_ms)
    repository = _Repository()
    repository.add(preview)
    use_case = RestoreCheckpoint(
        repository,
        _Locks(adapter),
        ConsumeConfirmToken(tokens, clock),
        clock,
    )
    return _Fixture(
        root=root,
        home=home,
        adapter=adapter,
        repository=repository,
        tokens=tokens,
        clock=clock,
        preview=preview,
        token_id=_TOKEN,
        use_case=use_case,
        head=head,
        ref=ref,
        index=index,
        capture=capture,
    )


def _confirm(fixture: _Fixture) -> ConsumeConfirmToken:
    return ConsumeConfirmToken(fixture.tokens, fixture.clock)


def _actor(*, session_id: str = _SESSION, project_id: str = _PROJECT) -> Actor:
    return Actor(project_id, session_id, _TAB)


def _operation(repository: _Repository, operation_id: str) -> _Operation:
    found = [item for item in repository.operations if item.operation_id == operation_id]
    if len(found) != 1:
        raise AssertionError(operation_id)
    return found[0]


def _audit(repository: _Repository) -> list[tuple[str, str, str | None]]:
    return [
        (item.operation_id, item.status, item.failure)
        for item in repository.operations
    ]


def _assert_git_unchanged(fixture: _Fixture) -> None:
    assert (fixture.root / ".git" / "HEAD").read_bytes() == fixture.head
    assert (fixture.root / ".git" / "refs" / "heads" / "main").read_bytes() == fixture.ref
    assert (fixture.root / ".git" / "index").read_bytes() == fixture.index


def _capture(root: Path) -> dict[str, _CaptureEntry]:
    captured: dict[str, _CaptureEntry] = {}
    for directory, _, files in os.walk(root, followlinks=False):
        current = Path(directory)
        for name in files:
            path = current / name
            relative = path.relative_to(root).as_posix()
            if relative == ".git" or relative.startswith(".git/"):
                continue
            if path.is_symlink():
                captured[relative] = _CaptureEntry(
                    "symlink",
                    os.fsencode(os.readlink(path)),
                    0o120000,
                )
            else:
                mode = path.stat().st_mode & 0o777
                captured[relative] = _CaptureEntry("file", path.read_bytes(), mode)
    return captured


def _restore_capture(root: Path, capture: dict[str, _CaptureEntry]) -> None:
    for child in list(root.iterdir()):
        if child.name == ".git":
            continue
        _remove_tree(child)
    for relative, entry in capture.items():
        path = root.joinpath(*relative.split("/"))
        path.parent.mkdir(parents=True, exist_ok=True)
        if entry.kind == "symlink":
            _ = path.symlink_to(os.fsdecode(entry.content))
        else:
            _ = path.write_bytes(entry.content)
            path.chmod(entry.mode)


def _remove_tree(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
        return
    for child in path.iterdir():
        _remove_tree(child)
    path.rmdir()


def _backup_refs(root: Path, home: Path) -> list[str]:
    text = _git(root, home, "for-each-ref", "--format=%(refname)", "refs/aconsole/checkpoints")
    return [line for line in text.splitlines() if line != _CHECKPOINT_REF]


def _ref_exists(root: Path, home: Path, ref: str) -> bool:
    completed = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", ref],
        cwd=root,
        env=_env(home),
        check=False,
        capture_output=True,
        text=True,
    )
    return completed.returncode == 0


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
