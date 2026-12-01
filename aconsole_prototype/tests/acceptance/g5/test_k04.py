"""K04: one queued research job per request id and redacted digest.

The test opens the real state database and the real D22 writer, uses the K03
redactor through the use case, and supplies a mock worker. The worker claims
the queued row through D22 before handing the already redacted task to a fake
provider. Two identical submits, including two concurrent ones, therefore
produce one job id and one provider task. A different digest under the same
request id is refused without a second row. The fixture secret never appears
in the provider payload or the diagnostic event.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.submit_research import (
    JobRef,
    ResearchRequest,
    ResearchTask,
    SubmissionDiagnostics,
    SubmitResearch,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.persistence.job_access import one
from infrastructure.persistence.job_repository import JobRepository, poll_job
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer
from infrastructure.persistence.research_job_store import SqliteResearchJobUnitOfWork
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_k04"
_OTHER_PROJECT = "prj_k04_other"
_REQUEST_ID = "req_k04_research"
_OTHER_REQUEST_ID = "req_k04_other"
_SECRET_TOKEN = "sk-fixture-k04-secret-1234567890"
_CONFIG_SECRET = "fixture-config-secret-42"

_COUNT_JOBS = "SELECT COUNT(*) FROM async_jobs"
_COUNT_REPLAYS = "SELECT COUNT(*) FROM operation_replays"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass
class _Provider:
    tasks: list[ResearchTask] = field(default_factory=list)

    def run(self, task: ResearchTask) -> None:
        self.tasks.append(task)


@dataclass
class _Diagnostics:
    events: list[SubmissionDiagnostics] = field(default_factory=list)

    def record(self, event: SubmissionDiagnostics) -> None:
        self.events.append(event)


@dataclass
class _Worker:
    repository: JobRepository
    writer: SqliteWriterThread
    project_id: str
    provider: _Provider
    starts: list[str] = field(default_factory=list)

    async def enqueue(self, task: ResearchTask) -> None:
        self.starts.append(task.job_id)
        claimed = await self.repository.claim_next_async(
            self.writer,
            self.project_id,
            JobKind.PERPLEXITY_DEEP,
            1_700_000_000_000,
        )
        if claimed is not None:
            assert claimed.job_id == task.job_id
            self.provider.run(task)


@dataclass(frozen=True, slots=True)
class _Rig:
    state: Path
    writer: SqliteWriterThread
    use_case: SubmitResearch
    worker: _Worker
    provider: _Provider
    diagnostics: _Diagnostics


def _request(
    field_text: str = "Summarize the index strategy.",
) -> ResearchRequest:
    return ResearchRequest(
        fields=(
            f"Authorization: Bearer {_CONFIG_SECRET}",
            f"context: api_key={_SECRET_TOKEN}",
            field_text,
        ),
        explicit_secret_values=(_CONFIG_SECRET,),
        mode="perplexity_deep",
        focus="internet",
    )


@pytest.mark.thread_unsafe
def test_repeat_returns_one_job_one_provider_task_and_one_diagnostic_path(
    tmp_path: Path,
) -> None:
    asyncio.run(_repeat(tmp_path))


@pytest.mark.thread_unsafe
def test_concurrent_repeats_return_one_job_and_one_task(tmp_path: Path) -> None:
    asyncio.run(_concurrent(tmp_path))


@pytest.mark.thread_unsafe
def test_same_request_id_with_another_digest_is_rejected(tmp_path: Path) -> None:
    asyncio.run(_digest_conflict(tmp_path))


@pytest.mark.thread_unsafe
def test_same_request_id_in_another_project_has_its_own_job(tmp_path: Path) -> None:
    asyncio.run(_project_scope(tmp_path))


async def _repeat(tmp_path: Path) -> None:
    rig = await _open(tmp_path / "project-a")
    try:
        principal = _Principal(_PROJECT)
        request = _request()

        first = await rig.use_case.submit(principal, _REQUEST_ID, request)
        second = await rig.use_case.submit(principal, _REQUEST_ID, request)

        assert isinstance(first, JobRef)
        assert first.job_id == second.job_id
        assert first.digest == second.digest
        assert first.created is True
        assert second.created is False
        assert first.request_id == second.request_id == _REQUEST_ID
        assert first.project_id == _PROJECT
        assert _count(rig.state, _COUNT_JOBS) == 1
        assert _count(rig.state, _COUNT_REPLAYS) == 1
        assert len(rig.worker.starts) == 1
        assert len(rig.provider.tasks) == 1

        task = rig.provider.tasks[0]
        assert task.job_id == first.job_id
        assert task.project_id == _PROJECT
        joined = "\n".join(task.fields)
        assert _SECRET_TOKEN not in joined
        assert _CONFIG_SECRET not in joined
        assert "[REDACTED]" in joined
        assert "Summarize the index strategy." in joined

        assert rig.diagnostics.events
        for event in rig.diagnostics.events:
            rendered = repr(event)
            assert _SECRET_TOKEN not in rendered
            assert _CONFIG_SECRET not in rendered
            assert event.job_id == first.job_id
        assert rig.diagnostics.events[0].replacements >= 2
        assert rig.diagnostics.events[0].byte_count == sum(
            len(field.encode("utf-8")) for field in task.fields
        )

        row = _job(rig.state, first.job_id)
        assert row.kind is JobKind.PERPLEXITY_DEEP
        assert row.ref_id == _REQUEST_ID
        assert row.status is JobStatus.RUNNING
    finally:
        await rig.writer.aclose()


async def _concurrent(tmp_path: Path) -> None:
    rig = await _open(tmp_path / "project-a")
    try:
        principal = _Principal(_PROJECT)
        request = _request()
        refs = await asyncio.gather(
            rig.use_case.submit(principal, _REQUEST_ID, request),
            rig.use_case.submit(principal, _REQUEST_ID, request),
        )

        assert refs[0].job_id == refs[1].job_id
        assert sum(1 for ref in refs if ref.created) == 1
        assert _count(rig.state, _COUNT_JOBS) == 1
        assert _count(rig.state, _COUNT_REPLAYS) == 1
        assert len(rig.provider.tasks) == 1
        assert rig.provider.tasks[0].job_id == refs[0].job_id
    finally:
        await rig.writer.aclose()


async def _digest_conflict(tmp_path: Path) -> None:
    rig = await _open(tmp_path / "project-a")
    try:
        principal = _Principal(_PROJECT)
        first = await rig.use_case.submit(principal, _REQUEST_ID, _request())

        with pytest.raises(AconsoleError) as conflict:
            _ = await rig.use_case.submit(
                principal,
                _REQUEST_ID,
                _request("A different research question."),
            )

        assert conflict.value.code == ErrorCode.INVALID_PARAMS
        assert conflict.value.category == ErrorCategory.VALIDATION
        assert conflict.value.details["check"] == "request_digest"
        assert _SECRET_TOKEN not in str(conflict.value)
        assert _CONFIG_SECRET not in str(conflict.value)
        assert _count(rig.state, _COUNT_JOBS) == 1
        assert _count(rig.state, _COUNT_REPLAYS) == 1
        assert len(rig.provider.tasks) == 1
        assert _job(rig.state, first.job_id).status is JobStatus.RUNNING
    finally:
        await rig.writer.aclose()


async def _project_scope(tmp_path: Path) -> None:
    rig_a = await _open(tmp_path / "project-a")
    rig_b = await _open(tmp_path / "project-b", project_id=_OTHER_PROJECT)
    try:
        request = _request()
        first = await rig_a.use_case.submit(_Principal(_PROJECT), _REQUEST_ID, request)
        other = await rig_b.use_case.submit(
            _Principal(_OTHER_PROJECT),
            _REQUEST_ID,
            request,
        )

        assert other.job_id != first.job_id
        assert other.project_id == _OTHER_PROJECT
        assert _count(rig_a.state, _COUNT_JOBS) == 1
        assert _count(rig_b.state, _COUNT_JOBS) == 1
    finally:
        await rig_b.writer.aclose()
        await rig_a.writer.aclose()


async def _open(root: Path, *, project_id: str = _PROJECT) -> _Rig:
    root.mkdir(parents=True, exist_ok=True)
    state = root / "state.db"
    upgrade(state)
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()
    repository = JobRepository()
    provider = _Provider()
    worker = _Worker(repository, writer, project_id, provider)
    diagnostics = _Diagnostics()
    use_case = SubmitResearch(
        SqliteResearchJobUnitOfWork(project_id, writer),
        worker=worker,
        diagnostics=diagnostics,
    )
    return _Rig(state, writer, use_case, worker, provider, diagnostics)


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


def _job(path: Path, job_id: str) -> Job:
    connection = sqlite3.connect(path)
    try:
        job = poll_job(connection, _PROJECT, job_id)
    finally:
        connection.close()
    assert job is not None
    return job
