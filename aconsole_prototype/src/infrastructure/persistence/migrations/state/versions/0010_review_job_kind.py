"""State revision 0010: admit the K10 review_diff async job kind.

``down_revision`` is ``0009``. SQLite cannot widen a CHECK constraint in
place, so the revision copies ``async_jobs`` into a STRICT replacement table
with the same columns and status/progress constraints, adds only
``review_diff`` to the kind dictionary, and renames the replacement. Existing
rows keep their ids, payloads, and timestamps.

Downgrade is deterministic: review jobs and their submit replay records are
removed before the table is rebuilt with the revision 0004 kind dictionary,
so a downgrade never has to insert a value the old CHECK rejects.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | None = None
depends_on: str | None = None

_OLD_KINDS = ("perplexity_deep", "gate_blast", "code_profile", "ci_run")
_NEW_KINDS = (*_OLD_KINDS, "review_diff")
_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
_COPY_ROWS_SQL = (
    "INSERT INTO async_jobs_0010 ("
    "job_id, kind, ref_id, status, progress_pct, stage_label, result_json, "
    "error_json, created_at_epoch_ms, updated_at_epoch_ms"
    ") SELECT "
    "job_id, kind, ref_id, status, progress_pct, stage_label, result_json, "
    "error_json, created_at_epoch_ms, updated_at_epoch_ms FROM async_jobs"
)


@contextmanager
def _ddl_batch() -> Generator[None]:
    op.execute("SAVEPOINT aconsole_review_job_kind_0010")
    try:
        yield
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_review_job_kind_0010")
        raise
    else:
        op.execute("RELEASE SAVEPOINT aconsole_review_job_kind_0010")


def upgrade() -> None:
    with _ddl_batch():
        _create_replacement(_NEW_KINDS)
        op.execute(_COPY_ROWS_SQL)
        op.execute("DROP TABLE async_jobs")
        op.execute("ALTER TABLE async_jobs_0010 RENAME TO async_jobs")


def downgrade() -> None:
    with _ddl_batch():
        op.execute("DELETE FROM operation_replays WHERE operation = 'research.review.submit'")
        op.execute("DELETE FROM async_jobs WHERE kind = 'review_diff'")
        _create_replacement(_OLD_KINDS)
        op.execute(_COPY_ROWS_SQL)
        op.execute("DROP TABLE async_jobs")
        op.execute("ALTER TABLE async_jobs_0010 RENAME TO async_jobs")


def _create_replacement(kinds: tuple[str, ...]) -> None:
    values = ", ".join(f"'{kind}'" for kind in kinds)
    statuses = ", ".join(f"'{status}'" for status in _STATUSES)
    op.execute(
        " ".join(
            (
                "CREATE TABLE async_jobs_0010 (",
                "job_id TEXT PRIMARY KEY,",
                "kind TEXT NOT NULL,",
                "ref_id TEXT,",
                "status TEXT NOT NULL,",
                "progress_pct INTEGER NOT NULL,",
                "stage_label TEXT NOT NULL,",
                "result_json TEXT,",
                "error_json TEXT,",
                "created_at_epoch_ms INTEGER NOT NULL,",
                "updated_at_epoch_ms INTEGER NOT NULL,",
                f"CONSTRAINT ck_async_jobs_kind CHECK (kind IN ({values})),",
                f"CONSTRAINT ck_async_jobs_status CHECK (status IN ({statuses})),",
                "CONSTRAINT ck_async_jobs_progress_pct CHECK (progress_pct BETWEEN 0 AND 100)",
                ") STRICT",
            )
        )
    )


__all__: list[str] = []
