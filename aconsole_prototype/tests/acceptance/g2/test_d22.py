"""D22: one queued job accepts exactly one running claim.

Two connections race for the same queued row; the conditional UPDATE may
produce one winner and one ``None``. Jobs of another kind, and a job in
another project's ``state.db``, stay queued. A completion can change only a
running row, and a poll exposes a stored ``action_required`` outcome while
the status column remains inside its CHECK dictionary.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path
from typing import TypeGuard

from domain.entities.job import Job, JobOutcome, JobOutcomeKind
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.persistence.job_repository import claim_next, complete_job, poll_job
from infrastructure.persistence.migrations.state import upgrade
from infrastructure.persistence.project_connection import open_project_writer

_PROJECT = "prj_d22"
_NOW_MS = 1_700_000_000_000
_JOB = "job_d22"
_OTHER_KIND = "job_d22_other_kind"
_OTHER_PROJECT_JOB = "job_d22_other_project"

_INSERT_JOB = " ".join(
    (
        "INSERT INTO async_jobs (",
        "job_id, kind, ref_id, status, progress_pct, stage_label,",
        "result_json, error_json, created_at_epoch_ms, updated_at_epoch_ms)",
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
    )
)
_SELECT_STATUS = "SELECT status, result_json FROM async_jobs WHERE job_id = ?"


def test_two_workers_claim_one_queued_job(tmp_path: Path) -> None:
    path = _open_state(tmp_path / "project-a")
    _seed(path, _JOB, JobKind.PERPLEXITY_DEEP, created_at_epoch_ms=_NOW_MS - 2_000)
    _seed(path, _OTHER_KIND, JobKind.CI_RUN, created_at_epoch_ms=_NOW_MS - 3_000)

    results = asyncio.run(_race(path))

    winners = [job for job in results if job is not None]
    assert len(winners) == 1
    winner = winners[0]
    assert winner.job_id == _JOB
    assert winner.status is JobStatus.RUNNING
    assert winner.project_id == _PROJECT
    assert winner.created_at_epoch_ms == _NOW_MS - 2_000
    assert winner.updated_at_epoch_ms == _NOW_MS
    assert _stored(path, _JOB) == ("running", None)
    assert _stored(path, _OTHER_KIND) == ("queued", None)

    follow_up = _claim_once(path, JobKind.PERPLEXITY_DEEP)
    assert follow_up is None


def test_oldest_queued_job_wins_and_another_kind_stays_queued(tmp_path: Path) -> None:
    path = _open_state(tmp_path / "project-a")
    _seed(path, "job_late", JobKind.GATE_BLAST, created_at_epoch_ms=_NOW_MS)
    _seed(path, "job_early", JobKind.GATE_BLAST, created_at_epoch_ms=_NOW_MS - 1)
    _seed(path, "job_other", JobKind.CODE_PROFILE, created_at_epoch_ms=_NOW_MS - 2)

    first = _claim_once(path, JobKind.GATE_BLAST)
    second = _claim_once(path, JobKind.GATE_BLAST)
    third = _claim_once(path, JobKind.GATE_BLAST)

    assert first is not None and first.job_id == "job_early"
    assert second is not None and second.job_id == "job_late"
    assert third is None
    assert _stored(path, "job_other") == ("queued", None)


def test_job_in_another_project_remains_queued(tmp_path: Path) -> None:
    project_a = _open_state(tmp_path / "project-a")
    project_b = _open_state(tmp_path / "project-b")
    _seed(project_a, _JOB, JobKind.PERPLEXITY_DEEP, created_at_epoch_ms=_NOW_MS - 1)
    _seed(
        project_b,
        _OTHER_PROJECT_JOB,
        JobKind.PERPLEXITY_DEEP,
        created_at_epoch_ms=_NOW_MS - 1,
    )

    claimed = _claim_once(project_a, JobKind.PERPLEXITY_DEEP)

    assert claimed is not None and claimed.job_id == _JOB
    assert _stored(project_b, _OTHER_PROJECT_JOB) == ("queued", None)


def test_completion_outside_running_keeps_the_stored_result(tmp_path: Path) -> None:
    path = _open_state(tmp_path / "project-a")
    _seed(
        path,
        "job_finished",
        JobKind.CI_RUN,
        status="succeeded",
        created_at_epoch_ms=_NOW_MS - 1,
        result_json='{"answer":42}',
    )

    returned = _complete_once(
        path,
        "job_finished",
        JobOutcome.action_required("provider_unauthorized", "Reconnect the provider"),
    )

    assert returned is not None
    assert returned.status is JobStatus.SUCCEEDED
    assert returned.result_json == '{"answer":42}'
    assert _stored(path, "job_finished") == ("succeeded", '{"answer":42}')


def test_poll_distinguishes_action_required_without_widening_status(tmp_path: Path) -> None:
    path = _open_state(tmp_path / "project-a")
    _seed(path, _JOB, JobKind.PERPLEXITY_DEEP, created_at_epoch_ms=_NOW_MS - 1)
    claimed = _claim_once(path, JobKind.PERPLEXITY_DEEP)
    assert claimed is not None

    completed = _complete_once(
        path,
        _JOB,
        JobOutcome.action_required("provider_unauthorized", "Reconnect the provider"),
    )
    assert completed is not None
    assert completed.status is JobStatus.FAILED

    connection = open_project_writer(path)
    try:
        polled = poll_job(connection, _PROJECT, _JOB)
    finally:
        connection.close()

    assert polled is not None
    assert polled.status is JobStatus.FAILED
    outcome = polled.outcome
    assert outcome is not None
    assert outcome.kind is JobOutcomeKind.ACTION_REQUIRED
    assert outcome.reason_code == "provider_unauthorized"
    assert outcome.is_action_required
    stored = _stored(path, _JOB)
    assert stored[0] == "failed"
    assert stored[1] is not None and "action_required" in stored[1]


def test_claim_reuses_the_callers_transaction(tmp_path: Path) -> None:
    path = _open_state(tmp_path / "project-a")
    _seed(path, _JOB, JobKind.PERPLEXITY_DEEP, created_at_epoch_ms=_NOW_MS - 1)
    connection = open_project_writer(path)
    try:
        _ = connection.execute("BEGIN IMMEDIATE").close()
        try:
            claimed = claim_next(connection, _PROJECT, JobKind.PERPLEXITY_DEEP, _NOW_MS)
            assert claimed is not None
            assert _stored_on(connection, _JOB) == ("running", None)
        finally:
            _ = connection.execute("ROLLBACK").close()
    finally:
        connection.close()

    assert _stored(path, _JOB) == ("queued", None)


async def _race(path: Path) -> list[Job | None]:
    barrier = threading.Barrier(2)

    async def worker() -> Job | None:
        return await asyncio.to_thread(_claim, path, barrier)

    return list(await asyncio.gather(worker(), worker()))


def _claim(path: Path, barrier: threading.Barrier) -> Job | None:
    connection = open_project_writer(path)
    try:
        _ = barrier.wait(timeout=10)
        return claim_next(connection, _PROJECT, JobKind.PERPLEXITY_DEEP, _NOW_MS)
    finally:
        connection.close()


def _claim_once(path: Path, kind: JobKind) -> Job | None:
    connection = open_project_writer(path)
    try:
        return claim_next(connection, _PROJECT, kind, _NOW_MS)
    finally:
        connection.close()


def _complete_once(path: Path, job_id: str, outcome: JobOutcome) -> Job | None:
    connection = open_project_writer(path)
    try:
        return complete_job(connection, _PROJECT, job_id, outcome, _NOW_MS)
    finally:
        connection.close()


def _open_state(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "state.db"
    upgrade(path)
    return path


def _seed(
    path: Path,
    job_id: str,
    kind: JobKind,
    *,
    created_at_epoch_ms: int,
    status: str = "queued",
    result_json: str | None = None,
) -> None:
    connection = open_project_writer(path)
    try:
        _ = connection.execute(
            _INSERT_JOB,
            (
                job_id,
                kind.value,
                "ref_d22",
                status,
                0,
                "queued",
                result_json,
                None,
                created_at_epoch_ms,
                created_at_epoch_ms,
            ),
        ).close()
    finally:
        connection.close()


def _stored(path: Path, job_id: str) -> tuple[str, str | None]:
    connection = open_project_writer(path)
    try:
        return _stored_on(connection, job_id)
    finally:
        connection.close()


def _stored_on(connection: sqlite3.Connection, job_id: str) -> tuple[str, str | None]:
    cursor = connection.execute(_SELECT_STATUS, (job_id,))
    try:
        raw: object = cursor.fetchone()  # pyright: ignore[reportAny]
    finally:
        cursor.close()
    if not _is_row(raw) or len(raw) != 2:
        raise AssertionError("expected one async_jobs row")
    status, result_json = raw[0], raw[1]
    if not isinstance(status, str):
        raise AssertionError("status must be text")
    if result_json is not None and not isinstance(result_json, str):
        raise AssertionError("result_json must be text or NULL")
    return status, result_json


def _is_row(value: object) -> TypeGuard[tuple[object, ...]]:
    return isinstance(value, tuple)
