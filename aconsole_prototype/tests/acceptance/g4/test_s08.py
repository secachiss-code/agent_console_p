"""S08: capture both integration OIDs and the exact diff without Git writes."""

from __future__ import annotations

import asyncio
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.preview_integration import (
    IntegrationPreview,
    IntegrationSnapshot,
    PreviewIntegration,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.work_session import WorkSession
from domain.enums.domain_enums import SessionStatus
from infrastructure.git.integration_preview_reader import IntegrationPreviewReader

_PROJECT = "prj-1"
_SESSION = "ses-1"
_TAB = "tab-1"
_TARGET_REF = "refs/heads/target"
_NOW = 1_700_000_000_000
_TTL = 60_000
_LIMIT = 30.0
_SOURCE = "source\n"
_TARGET = "target\n"
_BASE = "base\n"


@dataclass(frozen=True, slots=True)
class _Clock:
    now_ms: int = _NOW

    def epoch_ms(self) -> int:
        return self.now_ms


@dataclass(frozen=True, slots=True)
class _State:
    head: bytes
    refs: str
    index: bytes
    status: str
    files: dict[str, bytes]


@dataclass(slots=True)
class _Store:
    rows: dict[str, IntegrationPreview] = field(default_factory=dict)
    diffs: dict[str, str] = field(default_factory=dict)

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
        if row is None or (row.project_id, row.session_id) != (project_id, session_id):
            return None
        return row


@dataclass(slots=True)
class _Sessions:
    rows: dict[tuple[str, str], WorkSession]
    ignore_scope: bool = False
    calls: int = 0

    def get(self, project_id: str, session_id: str) -> WorkSession | None:
        self.calls += 1
        if self.ignore_scope:
            return next(
                (row for row in self.rows.values() if row.session_id == session_id),
                None,
            )
        return self.rows.get((project_id, session_id))


class _SpyGit:
    def __init__(self, inner: IntegrationPreviewReader) -> None:
        self._inner: IntegrationPreviewReader = inner
        self.calls: int = 0

    async def capture(self, worktree: Path, target_ref: str) -> IntegrationSnapshot:
        self.calls += 1
        return await self._inner.capture(worktree, target_ref)


@dataclass(frozen=True, slots=True)
class _Fixture:
    repo: Path
    home: Path
    session: WorkSession
    source_oid: str
    target_oid: str
    expected_diff: str
    sentinel: Path
    state: _State


def test_preview_returns_both_oids_and_exact_diff_without_git_writes(tmp_path: Path) -> None:
    asyncio.run(_captures_exact_preview(tmp_path))


async def _captures_exact_preview(tmp_path: Path) -> None:
    fixture = _prepare(tmp_path)
    store = _Store()
    sessions = _Sessions({(_PROJECT, _SESSION): fixture.session})
    use_case = PreviewIntegration(
        sessions,
        store,
        IntegrationPreviewReader(),
        clock=_Clock(),
        ttl_ms=_TTL,
    )

    preview = await asyncio.wait_for(
        use_case.preview(_Principal(_PROJECT), _SESSION, _TARGET_REF),
        _LIMIT,
    )

    assert preview.source_oid == fixture.source_oid
    assert preview.target_oid == fixture.target_oid
    assert preview.diff_ref == f".aconsole/previews/{preview.preview_id}.diff"
    assert preview.project_id == _PROJECT
    assert preview.session_id == _SESSION
    assert preview.expected_target_ref == _TARGET_REF
    assert preview.expires_at_ms == _NOW + _TTL
    assert store.rows[preview.preview_id] == preview
    assert store.diffs[preview.diff_ref] == fixture.expected_diff
    assert await store.load(_PROJECT, _SESSION, preview.preview_id) == preview
    assert await store.load("prj-other", _SESSION, preview.preview_id) is None
    assert _state(fixture.repo, fixture.home) == fixture.state
    assert not fixture.sentinel.exists()
    assert sessions.calls == 1

    WorkSession.assert_integration_fresh(
        preview.source_oid,
        preview.target_oid,
        fixture.source_oid,
        fixture.target_oid,
    )


def test_target_change_after_preview_is_stale_for_s07(tmp_path: Path) -> None:
    asyncio.run(_target_change_is_stale(tmp_path))


async def _target_change_is_stale(tmp_path: Path) -> None:
    fixture = _prepare(tmp_path)
    store = _Store()
    use_case = PreviewIntegration(
        _Sessions({(_PROJECT, _SESSION): fixture.session}),
        store,
        IntegrationPreviewReader(),
        clock=_Clock(),
    )
    preview = await asyncio.wait_for(
        use_case.preview(_Principal(_PROJECT), _SESSION, _TARGET_REF),
        _LIMIT,
    )

    _ = _git(fixture.repo, fixture.home, "switch", "--force", "target")
    _ = (fixture.repo / "src" / "app.py").write_text("target-moved\n", encoding="utf-8")
    _ = _git(fixture.repo, fixture.home, "add", "src/app.py")
    _ = _git(fixture.repo, fixture.home, "commit", "-m", "target moved")
    moved_target = _git(fixture.repo, fixture.home, "rev-parse", "HEAD")
    _ = _git(fixture.repo, fixture.home, "switch", "--force", "main")

    assert moved_target != preview.target_oid
    with pytest.raises(AconsoleError) as caught:
        WorkSession.assert_integration_fresh(
            preview.source_oid,
            preview.target_oid,
            fixture.source_oid,
            moved_target,
        )
    assert caught.value.code == ErrorCode.MERGE_PREVIEW_STALE
    assert caught.value.category == ErrorCategory.DOMAIN
    assert store.rows[preview.preview_id] == preview
    assert preview.target_oid == fixture.target_oid


def test_foreign_project_session_is_refused_before_git(tmp_path: Path) -> None:
    asyncio.run(_foreign_project_is_refused(tmp_path))


async def _foreign_project_is_refused(tmp_path: Path) -> None:
    fixture = _prepare(tmp_path)
    foreign = WorkSession(
        session_id="ses-foreign",
        project_id="prj-foreign",
        title="foreign",
        worktree_path=str(fixture.repo),
        status=SessionStatus.ACTIVE,
        writer_tab_id=_TAB,
    )
    before = _state(fixture.repo, fixture.home)
    store = _Store()
    git = _SpyGit(IntegrationPreviewReader())

    missing = _Sessions({("prj-foreign", foreign.session_id): foreign})
    use_case = PreviewIntegration(missing, store, git, clock=_Clock())
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.preview(_Principal(_PROJECT), foreign.session_id, _TARGET_REF),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.INVALID_PARAMS
    assert caught.value.category == ErrorCategory.VALIDATION

    leaking = _Sessions({("prj-foreign", foreign.session_id): foreign}, ignore_scope=True)
    use_case = PreviewIntegration(leaking, store, git, clock=_Clock())
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.preview(_Principal(_PROJECT), foreign.session_id, _TARGET_REF),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.INGEST_UNAUTHORIZED
    assert caught.value.category == ErrorCategory.SECURITY
    assert git.calls == 0
    assert store.rows == {}
    assert _state(fixture.repo, fixture.home) == before


def test_unsafe_target_ref_is_rejected_before_git(tmp_path: Path) -> None:
    asyncio.run(_unsafe_ref_is_rejected(tmp_path))


async def _unsafe_ref_is_rejected(tmp_path: Path) -> None:
    fixture = _prepare(tmp_path)
    before = _state(fixture.repo, fixture.home)
    store = _Store()
    git = _SpyGit(IntegrationPreviewReader())
    use_case = PreviewIntegration(
        _Sessions({(_PROJECT, _SESSION): fixture.session}),
        store,
        git,
        clock=_Clock(),
    )
    for ref in ("--output=/tmp/aconsole-preview", "../target", "refs/heads/target.lock"):
        with pytest.raises(AconsoleError) as caught:
            _ = await asyncio.wait_for(
                use_case.preview(_Principal(_PROJECT), _SESSION, ref),
                _LIMIT,
            )
        assert caught.value.code == ErrorCode.INVALID_PARAMS
        assert caught.value.category == ErrorCategory.VALIDATION
    assert git.calls == 0
    assert store.rows == {}
    assert _state(fixture.repo, fixture.home) == before


def test_unresolvable_target_ref_does_not_store_or_change_refs(tmp_path: Path) -> None:
    asyncio.run(_missing_ref_is_refused(tmp_path))


async def _missing_ref_is_refused(tmp_path: Path) -> None:
    fixture = _prepare(tmp_path)
    before = _state(fixture.repo, fixture.home)
    store = _Store()
    use_case = PreviewIntegration(
        _Sessions({(_PROJECT, _SESSION): fixture.session}),
        store,
        IntegrationPreviewReader(),
        clock=_Clock(),
    )
    with pytest.raises(AconsoleError) as caught:
        _ = await asyncio.wait_for(
            use_case.preview(_Principal(_PROJECT), _SESSION, "refs/heads/absent"),
            _LIMIT,
        )
    assert caught.value.code == ErrorCode.GIT_COMMAND_FAILED
    assert caught.value.category == ErrorCategory.INFRA
    assert store.rows == {}
    assert _state(fixture.repo, fixture.home) == before


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    tab_id: str = _TAB


def _prepare(tmp_path: Path) -> _Fixture:
    home = tmp_path / "home"
    repo = (tmp_path / "repo").resolve()
    home.mkdir()
    repo.mkdir()
    _ = _git(repo, home, "init", "-b", "main")
    _ = _git(repo, home, "config", "core.autocrlf", "false")
    (repo / "src").mkdir()
    _ = (repo / "src" / "app.py").write_text(_BASE, encoding="utf-8")
    _ = (repo / "shared.txt").write_text("same\n", encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "base")

    _ = _git(repo, home, "switch", "-c", "target")
    _ = (repo / "src" / "app.py").write_text(_TARGET, encoding="utf-8")
    _ = (repo / "docs").mkdir()
    _ = (repo / "docs" / "target.txt").write_text("target only\n", encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "target tree")
    target_oid = _git(repo, home, "rev-parse", "HEAD")

    _ = _git(repo, home, "switch", "main")
    _ = (repo / "src" / "app.py").write_text(_SOURCE, encoding="utf-8")
    _ = (repo / "src" / "feature.py").write_text("feature\n", encoding="utf-8")
    _ = _git(repo, home, "add", "-A")
    _ = _git(repo, home, "commit", "-m", "source tree")
    source_oid = _git(repo, home, "rev-parse", "HEAD")

    sentinel = tmp_path / "external-diff-ran"
    script = tmp_path / "external-diff.sh"
    _ = script.write_text(
        "#!/bin/sh\nprintf '%s\\n' ran >> " + _quote(sentinel) + "\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    _ = _git(repo, home, "config", "diff.external", str(script))
    hook = repo / ".git" / "hooks" / "reference-transaction"
    _ = hook.write_text(
        "#!/bin/sh\nprintf '%s\\n' hooked >> " + _quote(sentinel) + "\n",
        encoding="utf-8",
    )
    hook.chmod(0o755)

    _ = (repo / "staged.txt").write_text("staged\n", encoding="utf-8")
    _ = _git(repo, home, "add", "staged.txt")
    _ = (repo / "src" / "app.py").write_text("dirty worktree\n", encoding="utf-8")

    expected_diff = _git_raw(
        repo,
        home,
        "-c",
        "diff.external=",
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        source_oid,
        target_oid,
    )
    session = WorkSession(
        session_id=_SESSION,
        project_id=_PROJECT,
        title="S08",
        worktree_path=str(repo),
        status=SessionStatus.ACTIVE,
        writer_tab_id=_TAB,
    )
    return _Fixture(
        repo=repo,
        home=home,
        session=session,
        source_oid=source_oid,
        target_oid=target_oid,
        expected_diff=expected_diff,
        sentinel=sentinel,
        state=_state(repo, home),
    )


def _state(repo: Path, home: Path) -> _State:
    return _State(
        head=(repo / ".git" / "HEAD").read_bytes(),
        refs=_git(repo, home, "for-each-ref", "--format=%(refname) %(objectname)"),
        index=(repo / ".git" / "index").read_bytes(),
        status=_git(repo, home, "status", "--porcelain=v2", "--untracked-files=all"),
        files=_worktree_files(repo),
    )


def _worktree_files(repo: Path) -> dict[str, bytes]:
    found: dict[str, bytes] = {}
    for directory, _, files in os.walk(repo, followlinks=False):
        current = Path(directory)
        for name in files:
            path = current / name
            relative = path.relative_to(repo).as_posix()
            if relative == ".git" or relative.startswith(".git/"):
                continue
            found[relative] = path.read_bytes()
    return found


def _git(repo: Path, home: Path, *args: str) -> str:
    return _git_raw(repo, home, *args).strip()


def _git_raw(repo: Path, home: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=_env(home),
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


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
