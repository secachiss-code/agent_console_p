"""S07: apply an integration only while both previewed OIDs are still current."""

from __future__ import annotations

import asyncio
import os
import subprocess
import threading
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.interfaces.outbound.confirm_token_protocol import StoredConfirmToken
from application.use_cases.consume_confirm_token import ConsumeConfirmToken
from application.use_cases.integrate_session import (
    IntegrateSession,
    IntegrationGit,
    IntegrationOids,
    Principal,
    action_digest,
)
from application.use_cases.preview_integration import (
    IntegrationPreview,
    PreviewIntegration,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.git.integration_preview_reader import IntegrationPreviewReader
from infrastructure.git.integration_session_writer import IntegrationSessionWriter

_PROJECT = "prj-1"
_SESSION = "ses-1"
_TAB = "tab-1"
_TARGET_REF = "refs/heads/target"
_TOKEN = "token-1"
_BAD_TOKEN = "token-bad"
_NOW = 1_700_000_000_000
_TTL = 60_000
_LIMIT = 30.0


@dataclass(frozen=True, slots=True)
class _Clock:
    now_ms: int = _NOW

    def epoch_ms(self) -> int:
        return self.now_ms


@dataclass(frozen=True, slots=True)
class _GitState:
    head: bytes
    refs: str
    index: bytes


@dataclass(frozen=True, slots=True)
class _AuditRow:
    audit_id: str
    preview_id: str
    project_id: str
    session_id: str
    target_ref: str
    preview_source_oid: str
    preview_target_oid: str
    confirmed_source_oid: str
    confirmed_target_oid: str
    at_ms: int


@dataclass(slots=True)
class _Store:
    rows: dict[str, IntegrationPreview] = field(default_factory=dict)
    diffs: dict[str, str] = field(default_factory=dict)
    ignore_scope: bool = False

    async def save(self, preview: IntegrationPreview, diff: str) -> None:
        self.rows[preview.preview_id] = preview
        self.diffs[preview.diff_ref] = diff

    async def load(
        self,
        project_id: str,
        session_id: str,
        preview_id: str,
    ) -> IntegrationPreview | None:
        row = self.rows.get(preview_id)
        if row is None:
            return None
        if not self.ignore_scope and (row.project_id, row.session_id) != (
            project_id,
            session_id,
        ):
            return None
        return row


@dataclass(slots=True)
class _Sessions:
    rows: dict[tuple[str, str], WorkSession]

    def get(self, project_id: str, session_id: str) -> WorkSession | None:
        return self.rows.get((project_id, session_id))


@dataclass(slots=True)
class _Audit:
    rows: list[_AuditRow] = field(default_factory=list)
    fail: bool = False

    async def record_success(
        self,
        preview: IntegrationPreview,
        *,
        confirmed_source_oid: str,
        confirmed_target_oid: str,
        at_ms: int,
    ) -> str:
        if self.fail:
            raise RuntimeError("audit unavailable")
        audit_id = f"aud-{len(self.rows) + 1}"
        self.rows.append(
            _AuditRow(
                audit_id=audit_id,
                preview_id=preview.preview_id,
                project_id=preview.project_id,
                session_id=preview.session_id,
                target_ref=preview.expected_target_ref,
                preview_source_oid=preview.source_oid,
                preview_target_oid=preview.target_oid,
                confirmed_source_oid=confirmed_source_oid,
                confirmed_target_oid=confirmed_target_oid,
                at_ms=at_ms,
            )
        )
        return audit_id


class _Locks:
    def __init__(self) -> None:
        self._lock: asyncio.Lock = asyncio.Lock()
        self.entries: int = 0

    @asynccontextmanager
    async def lock_writer(self, principal: Principal) -> AsyncGenerator[None]:
        del principal
        async with self._lock:
            self.entries += 1
            yield


class _SpyGit:
    def __init__(self, inner: IntegrationGit) -> None:
        self._inner: IntegrationGit = inner
        self.reads: int = 0
        self.swaps: int = 0

    async def read_oids(
        self,
        worktree: Path,
        target_ref: str,
    ) -> IntegrationOids:
        self.reads += 1
        return await self._inner.read_oids(worktree, target_ref)

    async def compare_and_swap(
        self,
        worktree: Path,
        target_ref: str,
        source_oid: str,
        expected_target_oid: str,
    ) -> bool:
        self.swaps += 1
        return await self._inner.compare_and_swap(
            worktree,
            target_ref,
            source_oid,
            expected_target_oid,
        )


@dataclass(slots=True)
class _RacingGit:
    inner: IntegrationGit
    race: Callable[[], None]

    async def read_oids(
        self,
        worktree: Path,
        target_ref: str,
    ) -> IntegrationOids:
        actual = await self.inner.read_oids(worktree, target_ref)
        self.race()
        return actual

    async def compare_and_swap(
        self,
        worktree: Path,
        target_ref: str,
        source_oid: str,
        expected_target_oid: str,
    ) -> bool:
        return await self.inner.compare_and_swap(
            worktree,
            target_ref,
            source_oid,
            expected_target_oid,
        )


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str = _PROJECT
    session_id: str = _SESSION


@dataclass(slots=True)
class _Tokens:
    """Minimal thread-safe binding used by the real S06 use case."""

    clock: _Clock
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    _rows: dict[str, StoredConfirmToken] = field(
        default_factory=dict,
        init=False,
        repr=False,
    )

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
            now = self.clock.epoch_ms()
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


@dataclass(slots=True)
class _Harness:
    repo: Path
    home: Path
    session: WorkSession
    sessions: _Sessions
    store: _Store
    tokens: _Tokens
    audit: _Audit
    locks: _Locks
    clock: _Clock
    git: _SpyGit
    preview: IntegrationPreview
    source_oid: str
    target_oid: str
    use_case: IntegrateSession


def test_stale_preview_changes_neither_ref_nor_success_audit(tmp_path: Path) -> None:
    asyncio.run(_stale_after_preview(tmp_path))


async def _stale_after_preview(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    _ = _advance_source(harness.repo, harness.home)
    before = _state(harness.repo, harness.home)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.DOMAIN
    assert _state(harness.repo, harness.home) == before
    assert harness.audit.rows == []
    assert harness.git.swaps == 0
    assert not harness.tokens.consumed(_TOKEN)


@pytest.mark.parametrize("kind", ["source", "target"])
def test_changed_oid_is_refused_before_ref_write(tmp_path: Path, kind: str) -> None:
    asyncio.run(_changed_oid(tmp_path, kind))


async def _changed_oid(tmp_path: Path, kind: str) -> None:
    harness = await _harness(tmp_path / kind)
    if kind == "source":
        _ = _advance_source(harness.repo, harness.home)
    else:
        _ = _git(
            harness.repo,
            harness.home,
            "update-ref",
            _TARGET_REF,
            harness.source_oid,
        )
    before = _state(harness.repo, harness.home)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.DOMAIN
    assert _state(harness.repo, harness.home) == before
    assert harness.audit.rows == []
    assert harness.git.swaps == 0
    assert not harness.tokens.consumed(_TOKEN)


def test_target_cas_race_does_not_write_the_ref_or_success_audit(tmp_path: Path) -> None:
    asyncio.run(_target_cas_race(tmp_path))


async def _target_cas_race(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    rival = _rival_commit(harness.repo, harness.home, harness.target_oid)

    def race() -> None:
        _ = _git(
            harness.repo,
            harness.home,
            "update-ref",
            _TARGET_REF,
            rival,
        )

    racing = _RacingGit(harness.git, race)
    use_case = IntegrateSession(
        harness.sessions,
        harness.store,
        racing,
        harness.locks,
        harness.audit,
        ConsumeConfirmToken(harness.tokens, harness.clock),
        harness.clock,
    )

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.DOMAIN
    assert _git(harness.repo, harness.home, "rev-parse", _TARGET_REF) == rival
    assert harness.audit.rows == []
    assert harness.git.swaps == 1


def test_fresh_preview_applies_once_and_stores_the_confirmed_version(
    tmp_path: Path,
) -> None:
    asyncio.run(_fresh_preview(tmp_path))


async def _fresh_preview(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    before = _state(harness.repo, harness.home)

    result = await asyncio.wait_for(
        harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
        _LIMIT,
    )

    assert result.status == "succeeded"
    assert result.reason is None
    assert result.preview_id == harness.preview.preview_id
    assert result.project_id == _PROJECT
    assert result.session_id == _SESSION
    assert result.target_ref == _TARGET_REF
    assert result.preview_source_oid == harness.source_oid
    assert result.preview_target_oid == harness.target_oid
    assert result.confirmed_source_oid == harness.source_oid
    assert result.confirmed_target_oid == harness.source_oid
    assert result.audit_id == "aud-1"
    assert _git(harness.repo, harness.home, "rev-parse", _TARGET_REF) == harness.source_oid
    assert (harness.repo / ".git" / "HEAD").read_bytes() == before.head
    assert (harness.repo / ".git" / "index").read_bytes() == before.index
    assert harness.audit.rows == [
        _AuditRow(
            "aud-1",
            harness.preview.preview_id,
            _PROJECT,
            _SESSION,
            _TARGET_REF,
            harness.source_oid,
            harness.target_oid,
            harness.source_oid,
            harness.source_oid,
            _NOW,
        )
    ]
    assert harness.tokens.consumed(_TOKEN)
    assert harness.locks.entries == 1
    assert harness.git.reads == 1
    assert harness.git.swaps == 1

    after = _state(harness.repo, harness.home)
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert _state(harness.repo, harness.home) == after
    assert len(harness.audit.rows) == 1


def test_concurrent_fresh_preview_has_one_success_and_one_audit(tmp_path: Path) -> None:
    asyncio.run(_concurrent_preview(tmp_path))


async def _concurrent_preview(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    outcomes = await asyncio.gather(
        harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
        harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
        return_exceptions=True,
    )
    succeeded = [item for item in outcomes if not isinstance(item, BaseException)]
    refused = [item for item in outcomes if isinstance(item, AconsoleError)]
    assert len(succeeded) == 1
    assert len(refused) == 1
    assert refused[0].code == ErrorCode.MERGE_PREVIEW_STALE
    assert len(harness.audit.rows) == 1
    assert _git(harness.repo, harness.home, "rev-parse", _TARGET_REF) == harness.source_oid


def test_expired_preview_is_refused_before_git_and_token(tmp_path: Path) -> None:
    asyncio.run(_expired_preview(tmp_path))


async def _expired_preview(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    before = _state(harness.repo, harness.home)
    expired_clock = _Clock(harness.preview.expires_at_ms)
    use_case = IntegrateSession(
        harness.sessions,
        harness.store,
        harness.git,
        harness.locks,
        harness.audit,
        ConsumeConfirmToken(harness.tokens, expired_clock),
        expired_clock,
    )

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.VALIDATION
    assert _state(harness.repo, harness.home) == before
    assert harness.audit.rows == []
    assert harness.git.reads == 0
    assert harness.git.swaps == 0
    assert not harness.tokens.consumed(_TOKEN)


def test_foreign_scope_is_refused_before_git(tmp_path: Path) -> None:
    asyncio.run(_foreign_scope(tmp_path))


async def _foreign_scope(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    harness.store.ignore_scope = True
    before = _state(harness.repo, harness.home)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            harness.use_case.integrate(
                _Principal(project_id="prj-other", session_id="ses-other"),
                harness.preview.preview_id,
                _TOKEN,
            ),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.SCOPE_VIOLATION
    assert caught.value.category == ErrorCategory.SECURITY
    assert _state(harness.repo, harness.home) == before
    assert harness.audit.rows == []
    assert harness.git.reads == 0
    assert harness.git.swaps == 0


def test_wrong_confirm_token_is_refused_before_the_cas(tmp_path: Path) -> None:
    asyncio.run(_wrong_token(tmp_path))


async def _wrong_token(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    harness.tokens.record(
        _BAD_TOKEN,
        _SESSION,
        "f" * 64,
        harness.preview.expires_at_ms,
    )
    before = _state(harness.repo, harness.home)

    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            harness.use_case.integrate(_Principal(), harness.preview.preview_id, _BAD_TOKEN),
            _LIMIT,
        )

    assert caught.value.code == ErrorCode.CONFIRM_TOKEN_INVALID
    assert caught.value.category == ErrorCategory.SECURITY
    assert _state(harness.repo, harness.home) == before
    assert harness.audit.rows == []
    assert harness.git.swaps == 0
    assert not harness.tokens.consumed(_BAD_TOKEN)


def test_audit_failure_after_the_cas_reports_an_unknown_outcome(tmp_path: Path) -> None:
    asyncio.run(_audit_failure(tmp_path))


async def _audit_failure(tmp_path: Path) -> None:
    harness = await _harness(tmp_path)
    harness.audit.fail = True

    result = await asyncio.wait_for(
        harness.use_case.integrate(_Principal(), harness.preview.preview_id, _TOKEN),
        _LIMIT,
    )

    assert result.status == "outcome_unknown"
    assert result.reason == "audit_failed"
    assert result.audit_id == ""
    assert _git(harness.repo, harness.home, "rev-parse", _TARGET_REF) == harness.source_oid
    assert harness.audit.rows == []
    assert harness.tokens.consumed(_TOKEN)


async def _harness(tmp_path: Path, *, ttl_ms: int = _TTL) -> _Harness:
    repo, home, session, source_oid, target_oid = _repository(tmp_path)
    clock = _Clock()
    sessions = _Sessions({(_PROJECT, _SESSION): session})
    store = _Store()
    preview = await asyncio.wait_for(
        PreviewIntegration(
            sessions,
            store,
            IntegrationPreviewReader(),
            clock=clock,
            ttl_ms=ttl_ms,
        ).preview(_Principal(), _SESSION, _TARGET_REF),
        _LIMIT,
    )
    tokens = _Tokens(clock)
    tokens.record(_TOKEN, _SESSION, action_digest(preview), preview.expires_at_ms)
    audit = _Audit()
    locks = _Locks()
    git = _SpyGit(IntegrationSessionWriter())
    use_case = IntegrateSession(
        sessions,
        store,
        git,
        locks,
        audit,
        ConsumeConfirmToken(tokens, clock),
        clock,
    )
    return _Harness(
        repo=repo,
        home=home,
        session=session,
        sessions=sessions,
        store=store,
        tokens=tokens,
        audit=audit,
        locks=locks,
        clock=clock,
        git=git,
        preview=preview,
        source_oid=source_oid,
        target_oid=target_oid,
        use_case=use_case,
    )


def _repository(
    tmp_path: Path,
) -> tuple[Path, Path, WorkSession, str, str]:
    home = tmp_path / "home"
    repo = (tmp_path / "repo").resolve()
    home.mkdir(parents=True)
    repo.mkdir(parents=True)
    _ = _git(repo, home, "init", "-b", "main")
    _ = _git(repo, home, "config", "core.autocrlf", "false")
    _ = (repo / "base.txt").write_text("base\n", encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "base")

    _ = _git(repo, home, "switch", "-c", "target")
    for revision in range(1, 4):
        _ = (repo / "target.txt").write_text(
            f"target-{revision}\n",
            encoding="utf-8",
        )
        _ = _git(repo, home, "add", "target.txt")
        _ = _git(repo, home, "commit", "-m", f"target revision {revision}")
    target_oid = _git(repo, home, "rev-parse", "HEAD")

    _ = _git(repo, home, "switch", "-c", "source")
    (repo / "src").mkdir()
    _ = (repo / "src" / "worker.py").write_text("worker = 1\n", encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "source revision")
    source_oid = _git(repo, home, "rev-parse", "HEAD")

    session = WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="S07",
        worktree_path=str(repo),
        status=SessionStatus.ACTIVE,
        writer_tab_id=_TAB,
    )
    return repo, home, session, source_oid, target_oid


def _advance_source(repo: Path, home: Path) -> str:
    _ = (repo / "src" / "worker.py").write_text("worker = 2\n", encoding="utf-8")
    _ = _git(repo, home, "add", "src/worker.py")
    _ = _git(repo, home, "commit", "-m", "source moved")
    return _git(repo, home, "rev-parse", "HEAD")


def _rival_commit(repo: Path, home: Path, parent_oid: str) -> str:
    tree = _git(repo, home, "rev-parse", f"{parent_oid}^{{tree}}")
    return _git(
        repo,
        home,
        "commit-tree",
        tree,
        "-p",
        parent_oid,
        "-m",
        "rival target",
    )


def _state(repo: Path, home: Path) -> _GitState:
    return _GitState(
        head=(repo / ".git" / "HEAD").read_bytes(),
        refs=_git(repo, home, "for-each-ref", "--format=%(refname) %(objectname)"),
        index=(repo / ".git" / "index").read_bytes(),
    )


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
