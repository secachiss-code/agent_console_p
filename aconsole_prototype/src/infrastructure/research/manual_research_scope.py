"""Project ownership check for a manual research job.

``async_jobs`` has no project column. K04 already stores the owning project in
the ``research.submit`` replay row, so K05 confirms the job by finding that
replay under the confirmed project and matching its stored job id. A missing
or foreign replay is refused before any revision or completion is attempted.
"""

from __future__ import annotations

import sqlite3

from core.errors.aconsole_error import AconsoleError
from core.tools.json_text_parser import JsonTextParser
from domain.entities.job import Job
from domain.enums.domain_enums import JobKind
from infrastructure.persistence.replay_store import load_replay
from infrastructure.research.manual_research_payload import scope_key
from infrastructure.research.manual_research_validation import invalid, unauthorized

_SUBMIT_OPERATION = "research.submit"


def verify_job_scope(connection: sqlite3.Connection, project_id: str, job: Job) -> None:
    """Raise unless ``job`` belongs to ``project_id`` and is a research job."""
    if job.kind is not JobKind.PERPLEXITY_DEEP:
        invalid("job is not a research job", check="job_kind")
    if job.ref_id is None:
        unauthorized(project_id, job.job_id)
    record = load_replay(connection, _SUBMIT_OPERATION, scope_key(project_id), job.ref_id)
    if record is None:
        unauthorized(project_id, job.job_id)
    try:
        raw = JsonTextParser(record.outcome_json).parse()
    except AconsoleError:
        unauthorized(project_id, job.job_id)
    if not isinstance(raw, dict) or raw.get("job_id") != job.job_id:
        unauthorized(project_id, job.job_id)


__all__ = ["verify_job_scope"]
