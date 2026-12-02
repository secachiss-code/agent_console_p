"""K10: create an isolated review job for one redacted project diff.

The fixture is a real temporary Git worktree. A tracked file is modified with
an artificial Authorization header and API token, the local ``git diff`` is
stored as the review input, and the K08 provider runs against a local fake HTTP
port. The provider request may contain the safe diff but never either secret.
A before/after worktree digest, ``git status``, and ``HEAD`` prove that the
review read changed neither files nor Git state. A principal or diff source
bound to another project is refused before the provider is called.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.request_second_opinion import RequestSecondOpinion
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.git.scoped_diff_reader import ScopedDiffReader
from infrastructure.persistence.job_access import one
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.review_job_store import SqliteReviewJobUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.research.api_research_provider import ApiResearchProvider
from infrastructure.research.api_research_provider_http_dto import (
    HttpRequest,
    HttpResponse,
)

_PROJECT = "prj_k10"
_OTHER_PROJECT = "prj_k10_other"
_REQUEST_ID = "req_k10_review"
_SECRET_TOKEN = "sk-fixture-k10-review-secret-1234567890"
_CONFIG_SECRET = "fixture-k10-config-secret"
_DIFF_REF = "review/changes.patch"
_REVIEW = "The change is safe, but rename the helper for clarity."
_COUNT_JOBS = "SELECT COUNT(*) FROM async_jobs"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass
class _FakeHttp:
    """A local provider transcript; no external client is involved."""

    requests: list[HttpRequest] = field(default_factory=list)

    async def send(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        body = json.dumps(
            {
                "answer": _REVIEW,
                "sources": ["https://example.test/review"],
            }
        )
        return HttpResponse(200, body)


@dataclass(frozen=True, slots=True)
class _Rig:
    root: Path
    state: Path
    writer: SqliteWriterThread
    jobs: SqliteReviewJobUnitOfWork
    use_case: RequestSecondOpinion
    http: _FakeHttp
    provider: ApiResearchProvider


@pytest.mark.thread_unsafe
def test_provider_sees_redacted_diff_and_worktree_stays_unchanged(
    tmp_path: Path,
) -> None:
    asyncio.run(_review_once(tmp_path))


@pytest.mark.thread_unsafe
def test_repeat_returns_one_job_and_no_second_provider_call(tmp_path: Path) -> None:
    asyncio.run(_repeat(tmp_path))


@pytest.mark.thread_unsafe
def test_foreign_project_diff_is_refused_before_reading(tmp_path: Path) -> None:
    asyncio.run(_foreign_diff(tmp_path))


async def _review_once(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        before = _worktree_state(rig.root)
        ref = await rig.use_case.submit(_Principal(_PROJECT), _REQUEST_ID, _DIFF_REF)

        assert ref.created is True
        assert ref.project_id == _PROJECT
        assert ref.request_id == _REQUEST_ID
        assert ref.status == JobStatus.SUCCEEDED.value
        assert _count(rig.state, _COUNT_JOBS) == 1

        job = await rig.jobs.read(_PROJECT, ref.job_id)
        assert isinstance(job, Job)
        assert job.kind is JobKind.REVIEW_DIFF
        assert job.status is JobStatus.SUCCEEDED
        assert job.result_json is not None
        assert _REVIEW in job.result_json
        assert _SECRET_TOKEN not in job.result_json
        assert _CONFIG_SECRET not in job.result_json

        assert len(rig.http.requests) == 1
        request = rig.http.requests[0]
        sent = request.body.decode("utf-8")
        assert _SECRET_TOKEN not in sent
        assert _CONFIG_SECRET not in sent
        assert "[REDACTED]" in sent
        assert "rename the helper" in sent
        payload = JsonSerializer.loads(sent)
        assert isinstance(payload, dict)
        assert payload.get("mode") == "review_diff"
        assert payload.get("focus") == "diff"

        after = _worktree_state(rig.root)
        assert after == before
    finally:
        await rig.writer.aclose()


async def _repeat(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        first = await rig.use_case.submit(_Principal(_PROJECT), _REQUEST_ID, _DIFF_REF)
        second = await rig.use_case.submit(_Principal(_PROJECT), _REQUEST_ID, _DIFF_REF)

        assert first.job_id == second.job_id
        assert first.created is True
        assert second.created is False
        assert second.status == JobStatus.SUCCEEDED.value
        assert len(rig.http.requests) == 1
        assert _count(rig.state, _COUNT_JOBS) == 1
    finally:
        await rig.writer.aclose()


async def _foreign_diff(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    other_use_case = RequestSecondOpinion(
        rig.jobs,
        ScopedDiffReader(_OTHER_PROJECT, rig.root, scope=("review",)),
        provider=rig.provider,
    )
    try:
        with pytest.raises(AconsoleError) as refused:
            _ = await other_use_case.submit(
                _Principal(_PROJECT),
                "req_k10_foreign",
                _DIFF_REF,
            )
        assert refused.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert refused.value.category == ErrorCategory.SECURITY
        assert refused.value.details["check"] == "project"
        assert rig.http.requests == []
        assert _count(rig.state, _COUNT_JOBS) == 0
    finally:
        await rig.writer.aclose()


async def _open(tmp_path: Path) -> _Rig:
    root = _repository(tmp_path / "worktree")
    state = tmp_path / "state" / "project-a.db"
    state.parent.mkdir(parents=True, exist_ok=True)
    upgrade(state)
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()
    jobs = SqliteReviewJobUnitOfWork(_PROJECT, writer)
    http = _FakeHttp()
    provider = ApiResearchProvider(http, url="http://127.0.0.1:9/review")
    use_case = RequestSecondOpinion(
        jobs,
        ScopedDiffReader(_PROJECT, root, scope=("review",)),
        provider=provider,
        explicit_secrets=(_CONFIG_SECRET,),
    )
    return _Rig(root, state, writer, jobs, use_case, http, provider)


def _repository(root: Path) -> Path:
    root.mkdir(parents=True)
    _ = _git(root, "init", "-q")
    _ = _git(root, "config", "user.name", "K10 Fixture")
    _ = _git(root, "config", "user.email", "k10@example.test")
    target = root / "src" / "example.py"
    target.parent.mkdir()
    _ = target.write_text("def helper():\n    return 'safe'\n", encoding="utf-8")
    _ = _git(root, "add", "src/example.py")
    _ = _git(root, "commit", "-q", "-m", "initial")
    _ = target.write_text(
        "\n".join(
            (
                "def helper():",
                f"    Authorization: Bearer {_CONFIG_SECRET}",
                f"    api_key = '{_SECRET_TOKEN}'",
                "    return 'rename the helper'",
                "",
            )
        ),
        encoding="utf-8",
    )
    diff = _git(root, "diff", "--no-color", "HEAD")
    stored = root / _DIFF_REF
    stored.parent.mkdir()
    _ = stored.write_text(diff, encoding="utf-8")
    return root


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ("git", *args),
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def _worktree_state(root: Path) -> tuple[str, str, str]:
    status = _git(root, "status", "--porcelain=v1")
    head = _git(root, "rev-parse", "HEAD")
    digest = hashlib.sha256()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(".git/"):
            continue
        digest.update(relative.encode("utf-8") + b"\x00")
        digest.update(path.read_bytes())
    return status, head, digest.hexdigest()


def _count(path: Path, statement: str) -> int:
    connection = sqlite3.connect(path)
    try:
        raw = one(connection, statement, ())
    finally:
        connection.close()
    assert raw is not None and len(raw) == 1
    count = raw[0]
    assert isinstance(count, int) and not isinstance(count, bool)
    return count
