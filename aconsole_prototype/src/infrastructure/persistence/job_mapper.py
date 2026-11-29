"""Map one ``async_jobs`` row to the D22 ``Job`` entity.

Every column is checked before it reaches the domain object. The status and
kind values come from the same enums that describe the revision 0004 CHECK
constraints, so an unknown stored value is an integrity error rather than a
silently mislabelled job.
"""

from __future__ import annotations

import sqlite3

from domain.entities.job import Job
from domain.enums.domain_enums import JobKind, JobStatus
from infrastructure.persistence.job_sql import JOB_COLUMNS


def row_to_job(row: tuple[object, ...], project_id: str = "") -> Job:
    if len(row) != len(JOB_COLUMNS):
        shape = f"{len(row)} columns, expected {len(JOB_COLUMNS)}"
        raise sqlite3.IntegrityError(f"async_jobs row has an unexpected shape ({shape})")
    return Job(
        job_id=_text(row[0], "job_id"),
        kind=_kind(row[1]),
        ref_id=_optional_text(row[2], "ref_id"),
        status=_status(row[3]),
        progress_pct=_progress(row[4]),
        stage_label=_text(row[5], "stage_label"),
        result_json=_optional_text(row[6], "result_json"),
        error_json=_optional_text(row[7], "error_json"),
        created_at_epoch_ms=_int(row[8], "created_at_epoch_ms"),
        updated_at_epoch_ms=_int(row[9], "updated_at_epoch_ms"),
        project_id=project_id,
    )


def _text(value: object, column: str) -> str:
    if not isinstance(value, str):
        raise _integrity(column, "must be text")
    return value


def _optional_text(value: object, column: str) -> str | None:
    if value is None:
        return None
    return _text(value, column)


def _int(value: object, column: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise _integrity(column, "must be an integer")
    return value


def _progress(value: object) -> int:
    progress = _int(value, "progress_pct")
    if not 0 <= progress <= 100:
        raise _integrity("progress_pct", "must be between 0 and 100")
    return progress


def _kind(value: object) -> JobKind:
    if not isinstance(value, str):
        raise _integrity("kind", "must be text")
    try:
        return JobKind(value)
    except ValueError:
        raise _integrity("kind", f"has unknown value {value!r}") from None


def _status(value: object) -> JobStatus:
    if not isinstance(value, str):
        raise _integrity("status", "must be text")
    try:
        return JobStatus(value)
    except ValueError:
        raise _integrity("status", f"has unknown value {value!r}") from None


def _integrity(column: str, problem: str) -> sqlite3.IntegrityError:
    return sqlite3.IntegrityError(f"async_jobs.{column} {problem}")


__all__ = ["row_to_job"]
