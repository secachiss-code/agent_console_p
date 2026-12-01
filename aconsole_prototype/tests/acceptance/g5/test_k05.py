"""K05: import one manual research result for an existing job.

The test opens the real project writer, read pool, K01 revision store, K04
submit use case, and the K05 manual provider. A submitted job is claimed by
the mock worker, then the provider accepts a body with two source links. The
committed revision is read back with both links and the D22 job is terminal.
A repeat returns the same revision instead of appending another one.

The boundary checks cover a malformed URL before any write and a provider
scoped to another project: neither saves a result nor changes the job.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from application.use_cases.concept_source import ConceptSource, SourceLike
from application.use_cases.submit_research import (
    ResearchRequest,
    ResearchTask,
    SubmitResearch,
)
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.persistence.concept_revision_store import (
    SqliteConceptRevisionUnitOfWork,
)
from infrastructure.persistence.job_repository import JobRepository, poll_job
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.research_job_store import SqliteResearchJobUnitOfWork
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread
from infrastructure.research.manual_research_dto import SourceRef
from infrastructure.research.manual_research_provider import ManualResearchProvider

_PROJECT = "prj_k05"
_OTHER_PROJECT = "prj_k05_other"
_SLUG = "index-strategy"
_NOW_MS = 1_700_000_000_000

_BODY = "# Index Strategy\n\nUse covering indexes for the hot predicate."
_CHANGED_BODY = "# Index Strategy\n\nThis body must not replace the first one."
_SOURCES = (
    SourceRef(url="https://sqlite.org/queryplanner.html", title="Query planner"),
    SourceRef(url="https://example.test/covering-index", title="Covering index"),
)


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass
class _ClaimingWorker:
    writer: SqliteWriterThread
    project_id: str
    jobs: list[str] = field(default_factory=list)

    async def enqueue(self, task: ResearchTask) -> None:
        claimed = await JobRepository().claim_next_async(
            self.writer,
            self.project_id,
            JobKind.PERPLEXITY_DEEP,
            _NOW_MS,
        )
        assert claimed is not None
        assert claimed.job_id == task.job_id
        self.jobs.append(claimed.job_id)


@dataclass(frozen=True, slots=True)
class _Rig:
    state: Path
    writer: SqliteWriterThread
    reads: SqliteReadPool
    revisions: SqliteConceptRevisionUnitOfWork
    provider: ManualResearchProvider
    submit: SubmitResearch
    worker: _ClaimingWorker


@pytest.mark.thread_unsafe
def test_manual_import_commits_two_sources_and_repeats_one_revision(
    tmp_path: Path,
) -> None:
    asyncio.run(_manual_import(tmp_path))


@pytest.mark.thread_unsafe
def test_malformed_source_and_foreign_project_do_not_change_the_job(
    tmp_path: Path,
) -> None:
    asyncio.run(_boundaries(tmp_path))


@pytest.mark.thread_unsafe
def test_queued_job_is_started_and_completed_by_the_import(tmp_path: Path) -> None:
    asyncio.run(_queued(tmp_path))


async def _manual_import(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        job_id = await _submit(rig)
        first = await rig.provider.import_result(job_id, _BODY, _SOURCES)

        assert first.status == "complete"
        assert first.job_status is JobStatus.SUCCEEDED
        assert first.reused is False
        assert first.job_id == job_id
        assert first.project_id == _PROJECT
        assert first.slug == _SLUG
        assert first.revision_num == 1
        assert first.sources == _SOURCES

        revision = await rig.revisions.read_revision(_SLUG, 1)
        assert revision is not None
        assert revision.revision_id == first.revision_id
        assert revision.markdown_content == _BODY
        assert revision.research_mode == "manual"
        assert revision.author_role == "human"
        assert revision.status == "verified"
        assert _source_urls(revision.body.sources) == tuple(source.url for source in _SOURCES)

        completed = _job(rig.state, job_id)
        assert completed.status is JobStatus.SUCCEEDED
        assert completed.outcome is not None
        assert completed.outcome.kind.value == "complete"

        repeat = await rig.provider.import_result(job_id, _BODY, _SOURCES)
        assert repeat.reused is True
        assert repeat.revision_id == first.revision_id
        assert repeat.revision_num == 1
        assert [item.revision_num for item in await rig.revisions.read_history(_SLUG)] == [1]
        assert _job(rig.state, job_id).status is JobStatus.SUCCEEDED

        with pytest.raises(AconsoleError) as conflict:
            _ = await rig.provider.import_result(job_id, _CHANGED_BODY, _SOURCES)
        assert conflict.value.code == ErrorCode.INVALID_PARAMS
        assert conflict.value.details["check"] == "request_digest"
        assert [item.revision_num for item in await rig.revisions.read_history(_SLUG)] == [1]
    finally:
        await _close(rig)


async def _boundaries(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        job_id = await _submit(rig)
        malformed = (SourceRef(url="not a URL", title="Broken"),)

        with pytest.raises(AconsoleError) as bad_url:
            _ = await rig.provider.import_result(job_id, _BODY, malformed)
        assert bad_url.value.code == ErrorCode.INVALID_PARAMS
        assert bad_url.value.details["check"] == "sources"
        assert await rig.revisions.read_history(_SLUG) == ()
        assert _job(rig.state, job_id).status is JobStatus.RUNNING

        foreign = ManualResearchProvider(_OTHER_PROJECT, rig.writer)
        with pytest.raises(AconsoleError) as foreign_before:
            _ = await foreign.import_result(job_id, _BODY, _SOURCES)
        assert foreign_before.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert await rig.revisions.read_history(_SLUG) == ()
        assert _job(rig.state, job_id).status is JobStatus.RUNNING

        imported = await rig.provider.import_result(job_id, _BODY, _SOURCES)
        assert imported.revision_id
        with pytest.raises(AconsoleError) as foreign_after:
            _ = await foreign.import_result(job_id, _BODY, _SOURCES)
        assert foreign_after.value.code == ErrorCode.INGEST_UNAUTHORIZED

        history = await rig.revisions.read_history(_SLUG)
        assert [item.revision_num for item in history] == [1]
        assert history[0].revision_id == imported.revision_id
        assert _job(rig.state, job_id).status is JobStatus.SUCCEEDED
    finally:
        await _close(rig)


async def _queued(tmp_path: Path) -> None:
    rig = await _open(tmp_path)
    try:
        queued_submit = SubmitResearch(
            SqliteResearchJobUnitOfWork(_PROJECT, rig.writer),
        )
        ref = await queued_submit.submit(
            _Principal(_PROJECT),
            "queued-result",
            ResearchRequest(fields=("Summarize the queued result.",), mode="manual"),
        )
        assert _job(rig.state, ref.job_id).status is JobStatus.QUEUED

        result = await rig.provider.import_result(ref.job_id, _BODY, _SOURCES)
        assert result.status == "complete"
        assert result.slug == "queued-result"
        assert result.revision_num == 1
        assert _job(rig.state, ref.job_id).status is JobStatus.SUCCEEDED
        history = await rig.revisions.read_history("queued-result")
        assert [item.revision_num for item in history] == [1]
    finally:
        await _close(rig)


async def _submit(rig: _Rig) -> str:
    ref = await rig.submit.submit(
        _Principal(_PROJECT),
        _SLUG,
        ResearchRequest(fields=("Summarize the index strategy.",), mode="manual"),
    )
    assert rig.worker.jobs == [ref.job_id]
    assert _job(rig.state, ref.job_id).status is JobStatus.RUNNING
    return ref.job_id


async def _open(tmp_path: Path) -> _Rig:
    state = tmp_path / "state.db"
    upgrade(state)
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state, size=2, connect=open_project_reader)
    worker = _ClaimingWorker(writer, _PROJECT)
    return _Rig(
        state=state,
        writer=writer,
        reads=reads,
        revisions=SqliteConceptRevisionUnitOfWork(
            _PROJECT,
            writer,
            reads,
            clock_ms=lambda: _NOW_MS,
        ),
        provider=ManualResearchProvider(_PROJECT, writer),
        submit=SubmitResearch(
            SqliteResearchJobUnitOfWork(_PROJECT, writer),
            worker=worker,
        ),
        worker=worker,
    )


async def _close(rig: _Rig) -> None:
    rig.reads.close()
    await rig.writer.aclose()


def _job(path: Path, job_id: str) -> Job:
    connection = sqlite3.connect(path)
    try:
        job = poll_job(connection, _PROJECT, job_id)
    finally:
        connection.close()
    assert job is not None
    return job


def _source_urls(sources: tuple[SourceLike, ...]) -> tuple[str, ...]:
    urls: list[str] = []
    for source in sources:
        if isinstance(source, str):
            urls.append(source)
        elif isinstance(source, ConceptSource):
            urls.append(source.url)
        else:
            url = source.get("url")
            assert isinstance(url, str)
            urls.append(url)
    return tuple(urls)
