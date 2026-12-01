"""K06: poll one research job without crossing project or secret boundaries.

The test opens two real project state databases. Project A owns queued,
running, complete, action-required, and failed jobs; project B has its own
reader. A reads every state and gets a bounded failure summary. B receives the
same refusal for A's job id as for an unknown id, and A's reader refuses B
before any lookup. A fake reader that raises an exception containing a token
also cannot leak that token through the poll error.
"""

from __future__ import annotations

import asyncio
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from application.use_cases.poll_research_job import PollResearchJob, ResearchState
from application.use_cases.submit_research import ResearchRequest, SubmitResearch
from core.errors.aconsole_error import AconsoleError
from core.errors.error_code import ErrorCode
from core.tools.json_serializer import JsonSerializer
from core.tools.json_text_parser import JsonValue
from domain.entities.job import Job
from domain.entities.job_outcome import JobOutcome
from domain.enums.domain_enums import JobKind, JobOutcomeKind, JobStatus
from infrastructure.persistence.job_repository import JobRepository
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import (
    open_project_reader,
    open_project_writer,
)
from infrastructure.persistence.research_job_reader import SqliteResearchJobReader
from infrastructure.persistence.research_job_store import SqliteResearchJobUnitOfWork
from infrastructure.persistence.sqlite_read_pool import SqliteReadPool
from infrastructure.persistence.sqlite_writer_thread import SqliteWriterThread

_PROJECT = "prj_k06"
_OTHER_PROJECT = "prj_k06_other"
_NOW_MS = 1_700_000_000_000
_SECRET_TOKEN = "sk-fixture-k06-secret-1234567890"


@dataclass(frozen=True, slots=True)
class _Principal:
    project_id: str
    project_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.project_ids:
            object.__setattr__(self, "project_ids", frozenset({self.project_id}))


@dataclass(frozen=True, slots=True)
class _ExplodingReader:
    project_id: str

    def read_for_project(self, project_id: str, job_id: str) -> Job | None:
        raise RuntimeError(f"provider rejected {_SECRET_TOKEN} for {project_id}/{job_id}")


@dataclass(frozen=True, slots=True)
class _Rig:
    state: Path
    writer: SqliteWriterThread
    reads: SqliteReadPool
    submit: SubmitResearch
    poll: PollResearchJob


@pytest.mark.thread_unsafe
def test_owner_reads_queued_running_terminal_and_safe_failures(tmp_path: Path) -> None:
    asyncio.run(_owner_states(tmp_path))


@pytest.mark.thread_unsafe
def test_foreign_ids_are_refused_without_revealing_existence(tmp_path: Path) -> None:
    asyncio.run(_foreign_scope(tmp_path))


@pytest.mark.thread_unsafe
def test_fake_exception_with_a_token_is_sanitized(tmp_path: Path) -> None:
    asyncio.run(_exploding_reader(tmp_path))


async def _owner_states(tmp_path: Path) -> None:
    rig = await _open(tmp_path / "project-a", _PROJECT)
    try:
        running = await _submit(rig, "running-state")
        await _claim(rig, running)

        complete = await _submit(rig, "complete-state")
        await _claim(rig, complete)
        await _complete(rig, complete, JobOutcome.complete())

        action = await _submit(rig, "action-state")
        await _claim(rig, action)
        token_message = f"Reconnect the provider; rejected {_SECRET_TOKEN}"
        await _complete(
            rig,
            action,
            JobOutcome.action_required("provider_unauthorized", token_message),
        )

        failed = await _submit(rig, "failed-state")
        await _claim(rig, failed)
        await _complete(
            rig,
            failed,
            JobOutcome.retryable_failure("provider_timeout", token_message),
        )
        _set_error(
            rig.state,
            failed,
            {
                "code": "RESEARCH_TIMEOUT",
                "message": f"fake exception at provider: {_SECRET_TOKEN}",
                "retryable": True,
            },
        )

        queued = await _submit(rig, "queued-state")

        queued_view = await rig.poll.poll(_Principal(_PROJECT), queued)
        running_view = await rig.poll.poll(_Principal(_PROJECT), running)
        complete_view = await rig.poll.poll(_Principal(_PROJECT), complete)
        action_view = await rig.poll.poll(_Principal(_PROJECT), action)
        failed_view = await rig.poll.poll(_Principal(_PROJECT), failed)

        assert queued_view.job_id == queued
        assert queued_view.project_id == _PROJECT
        assert queued_view.request_id == "queued-state"
        assert queued_view.kind is JobKind.PERPLEXITY_DEEP
        assert queued_view.status is JobStatus.QUEUED
        assert queued_view.state is ResearchState.QUEUED
        assert queued_view.progress_pct == 0
        assert queued_view.stage_label == "queued"
        assert queued_view.terminal is False
        assert queued_view.outcome is None
        assert queued_view.error is None
        assert queued_view.action_required is False

        assert running_view.status is JobStatus.RUNNING
        assert running_view.state is ResearchState.RUNNING
        assert running_view.outcome is None
        assert running_view.error is None
        assert running_view.action_required is False

        assert complete_view.state is ResearchState.TERMINAL
        assert complete_view.status is JobStatus.SUCCEEDED
        assert complete_view.terminal is True
        assert complete_view.outcome is not None
        assert complete_view.outcome.kind is JobOutcomeKind.COMPLETE
        assert complete_view.error is None
        assert complete_view.action_required is False

        assert action_view.status is JobStatus.FAILED
        assert action_view.action_required is True
        assert action_view.action is not None
        assert action_view.action.kind is JobOutcomeKind.ACTION_REQUIRED
        assert action_view.reason_code == "provider_unauthorized"
        assert action_view.message is not None
        assert "[REDACTED]" in action_view.message
        assert action_view.error is not None
        assert action_view.error.code == "provider_unauthorized"

        assert failed_view.state is ResearchState.TERMINAL
        assert failed_view.status is JobStatus.FAILED
        assert failed_view.error is not None
        assert failed_view.error.code == "RESEARCH_TIMEOUT"
        assert failed_view.error.retryable is True
        assert failed_view.message is not None
        assert "[REDACTED]" in failed_view.message

        saved_diagnostics = [
            repr(view)
            for view in (
                queued_view,
                running_view,
                complete_view,
                action_view,
                failed_view,
            )
        ]
        assert all(_SECRET_TOKEN not in payload for payload in saved_diagnostics)
        for view in (queued_view, running_view, complete_view, action_view, failed_view):
            assert not hasattr(view, "result_json")
            assert not hasattr(view, "error_json")
    finally:
        await _close(rig)


async def _foreign_scope(tmp_path: Path) -> None:
    rig_a = await _open(tmp_path / "project-a", _PROJECT)
    rig_b = await _open(tmp_path / "project-b", _OTHER_PROJECT)
    try:
        owned = await _submit(rig_a, "owned-state")
        await _claim(rig_a, owned)
        await _complete(rig_a, owned, JobOutcome.complete())

        with pytest.raises(AconsoleError) as foreign:
            _ = await rig_b.poll.poll(_Principal(_OTHER_PROJECT), owned)
        with pytest.raises(AconsoleError) as missing:
            _ = await rig_b.poll.poll(_Principal(_OTHER_PROJECT), "job_k06_missing")

        assert foreign.value.code == ErrorCode.INVALID_PARAMS
        assert foreign.value.details["check"] == "job"
        assert str(foreign.value) == str(missing.value)
        assert dict(foreign.value.details) == dict(missing.value.details)
        assert owned not in str(foreign.value)

        with pytest.raises(AconsoleError) as scoped:
            _ = await rig_a.poll.poll(_Principal(_OTHER_PROJECT), owned)
        assert scoped.value.code == ErrorCode.INGEST_UNAUTHORIZED
        assert scoped.value.details["check"] == "project"
        assert owned not in str(scoped.value)

        assert (await rig_a.poll.poll(_Principal(_PROJECT), owned)).status is JobStatus.SUCCEEDED
    finally:
        await _close(rig_b)
        await _close(rig_a)


async def _exploding_reader(tmp_path: Path) -> None:
    _ = tmp_path
    poll = PollResearchJob(_ExplodingReader(_PROJECT))
    with pytest.raises(AconsoleError) as failed:
        _ = await poll.poll(_Principal(_PROJECT), "job_k06_boom")
    assert failed.value.code == ErrorCode.POLICY_UNSUPPORTED
    assert failed.value.details["check"] == "job_read"
    assert _SECRET_TOKEN not in str(failed.value)
    assert _SECRET_TOKEN not in repr(failed.value.details)
    assert "[REDACTED]" in repr(failed.value.details)
    assert failed.value.__cause__ is None


async def _submit(rig: _Rig, request_id: str) -> str:
    ref = await rig.submit.submit(
        _Principal(_PROJECT),
        request_id,
        ResearchRequest(fields=(f"Research {request_id}.",), mode="perplexity_deep"),
    )
    return ref.job_id


async def _claim(rig: _Rig, job_id: str) -> None:
    claimed = await JobRepository().claim_next_async(
        rig.writer,
        _PROJECT,
        JobKind.PERPLEXITY_DEEP,
        _NOW_MS,
    )
    assert claimed is not None
    assert claimed.job_id == job_id


async def _complete(rig: _Rig, job_id: str, outcome: JobOutcome) -> None:
    completed = await JobRepository().complete_async(
        rig.writer,
        _PROJECT,
        job_id,
        outcome,
        _NOW_MS,
    )
    assert completed is not None
    assert completed.job_id == job_id


def _set_error(path: Path, job_id: str, payload: dict[str, JsonValue]) -> None:
    connection = sqlite3.connect(path)
    try:
        _ = connection.execute(
            "UPDATE async_jobs SET error_json = ? WHERE job_id = ?",
            (JsonSerializer.dumps(payload), job_id),
        ).close()
        connection.commit()
    finally:
        connection.close()


async def _open(root: Path, project_id: str) -> _Rig:
    root.mkdir(parents=True, exist_ok=True)
    state = root / "state.db"
    upgrade(state)
    writer = SqliteWriterThread(state, connect=open_project_writer)
    writer.start()

    def ping(connection: sqlite3.Connection) -> None:
        connection.execute("SELECT 1").close()

    _ = await writer.submit(ping)
    reads = SqliteReadPool(state, size=2, connect=open_project_reader)
    reader = SqliteResearchJobReader(project_id, reads)
    return _Rig(
        state=state,
        writer=writer,
        reads=reads,
        submit=SubmitResearch(SqliteResearchJobUnitOfWork(project_id, writer)),
        poll=PollResearchJob(reader),
    )


async def _close(rig: _Rig) -> None:
    rig.reads.close()
    await rig.writer.aclose()
