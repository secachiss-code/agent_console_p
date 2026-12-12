"""State revision 0013: the file inventory, check runs and session baselines.

``down_revision`` is ``0012``. ``project_revision`` is one row: ``revision``
grows with the inventory, ``state_seq`` with every change a reader can see.
``file_inventory`` describes the current bytes of each file; ``code_files``
keeps the last parsed symbols, so different digests mean outdated symbols.
``analysis_results`` names a validated report by the hash of its inputs, and
``analysis_targets`` holds the newest wanted key of each check scope. A
baseline refers to results by key instead of copying the findings.
"""

from __future__ import annotations

from alembic import op

revision: str = "0013"
down_revision: str = "0012"
branch_labels = None
depends_on = None

_SCHEMA: tuple[str, ...] = (
    """CREATE TABLE project_revision (
        id INTEGER PRIMARY KEY CHECK(id = 1),
        revision INTEGER NOT NULL,
        state_seq INTEGER NOT NULL,
        updated_at_epoch_ms INTEGER NOT NULL
    ) STRICT""",
    "INSERT INTO project_revision VALUES (1, 0, 0, 0)",
    """CREATE TABLE file_inventory (
        path TEXT PRIMARY KEY,
        digest TEXT NOT NULL,
        size INTEGER NOT NULL,
        state TEXT NOT NULL CHECK(state IN
            ('parsed', 'text', 'syntax_error', 'unreadable', 'too_large')),
        error TEXT NOT NULL DEFAULT '',
        revision INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE analysis_runs (
        run_id TEXT PRIMARY KEY,
        extension_id TEXT NOT NULL,
        check_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('lint', 'security', 'profile')),
        package_sha256 TEXT NOT NULL,
        revision INTEGER NOT NULL,
        trigger_kind TEXT NOT NULL CHECK(trigger_kind IN ('on_change', 'manual')),
        state TEXT NOT NULL CHECK(state IN
            ('running', 'succeeded', 'failed', 'timed_out', 'unavailable', 'cancelled')),
        files INTEGER NOT NULL,
        started_at_epoch_ms INTEGER NOT NULL,
        finished_at_epoch_ms INTEGER,
        reason TEXT NOT NULL DEFAULT '',
        measurement_json TEXT
    ) STRICT""",
    "CREATE INDEX idx_analysis_runs_started ON analysis_runs(started_at_epoch_ms)",
    """CREATE TABLE analysis_results (
        input_key TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES analysis_runs(run_id) ON DELETE CASCADE
    ) STRICT""",
    "CREATE INDEX idx_analysis_results_run ON analysis_results(run_id)",
    """CREATE TABLE analysis_findings (
        input_key TEXT NOT NULL REFERENCES analysis_results(input_key) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL,
        rule TEXT NOT NULL,
        severity TEXT NOT NULL CHECK(severity IN ('error', 'warning', 'info')),
        path TEXT NOT NULL,
        line INTEGER NOT NULL,
        col INTEGER NOT NULL,
        message TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        PRIMARY KEY (input_key, ordinal)
    ) STRICT""",
    """CREATE TABLE analysis_targets (
        extension_id TEXT NOT NULL,
        check_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        input_key TEXT NOT NULL,
        tool_key TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('pending', 'fresh', 'failed')),
        run_id TEXT,
        PRIMARY KEY (extension_id, check_id, scope)
    ) STRICT""",
    """CREATE TABLE session_baselines (
        session_id TEXT PRIMARY KEY REFERENCES work_sessions(session_id) ON DELETE CASCADE,
        revision INTEGER NOT NULL,
        created_at_epoch_ms INTEGER NOT NULL
    ) STRICT""",
    """CREATE TABLE session_baseline_checks (
        session_id TEXT NOT NULL REFERENCES session_baselines(session_id) ON DELETE CASCADE,
        extension_id TEXT NOT NULL,
        check_id TEXT NOT NULL,
        tool_key TEXT NOT NULL,
        PRIMARY KEY (session_id, extension_id, check_id)
    ) STRICT""",
    """CREATE TABLE session_baseline_scopes (
        session_id TEXT NOT NULL REFERENCES session_baselines(session_id) ON DELETE CASCADE,
        extension_id TEXT NOT NULL,
        check_id TEXT NOT NULL,
        scope TEXT NOT NULL,
        input_key TEXT,
        PRIMARY KEY (session_id, extension_id, check_id, scope)
    ) STRICT""",
    "CREATE INDEX idx_session_baseline_scopes_key ON session_baseline_scopes(input_key)",
)
_TABLES = ("session_baseline_scopes", "session_baseline_checks", "session_baselines",
           "analysis_targets", "analysis_findings", "analysis_results", "analysis_runs",
           "file_inventory", "project_revision")


def upgrade() -> None:
    op.execute("SAVEPOINT aconsole_analysis_0013")
    try:
        for statement in _SCHEMA:
            op.execute(statement)
    except BaseException:
        op.execute("ROLLBACK TO SAVEPOINT aconsole_analysis_0013")
        raise
    finally:
        op.execute("RELEASE SAVEPOINT aconsole_analysis_0013")


def downgrade() -> None:
    for table in _TABLES:
        op.drop_table(table)
