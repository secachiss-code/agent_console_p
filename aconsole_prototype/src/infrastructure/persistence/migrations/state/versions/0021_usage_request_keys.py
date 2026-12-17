"""State revision 0021: the provider's key of a request and the certainty of its boundaries.

``provider_request_key`` names one provider request within the project and
agent (a Claude or OpenCode message in its provider session, a Codex record in
one generation of its rollout); a partial unique index lets a repeat in any
work session add nothing. ``requests_known`` is 1 when the row is exactly one
request and 0 when it holds confirmed tokens of an unknown number of requests.
Rows written before this revision keep ``NULL`` key and are still guarded by
``event_fingerprint``. The old reader of Claude transcripts and OpenCode
sessions stored one row per finished message, so those rows are marked as
exact; the other old rows keep an unknown precision.

``usage_sources`` gains ``rotated`` (a log was rotated, truncated or rewritten
and the boundary of new usage could not be found: a gap in coverage) and
``conflicts`` (repeats of a known request with other counters; the first row
is kept).
"""

from alembic import op

revision: str = "0021"
down_revision: str = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE token_usage_events ADD COLUMN provider_session_id TEXT")
    op.execute("ALTER TABLE token_usage_events ADD COLUMN provider_request_key TEXT")
    op.execute("""ALTER TABLE token_usage_events ADD COLUMN requests_known INTEGER
        CHECK (requests_known IN (0, 1))""")
    op.execute("""UPDATE token_usage_events SET requests_known = 1
        WHERE source = 'usage_log' AND agent_kind IN ('claude', 'opencode')""")
    op.execute("""CREATE UNIQUE INDEX ux_usage_provider_request
        ON token_usage_events(project_id, agent_kind, provider_request_key)
        WHERE provider_request_key IS NOT NULL""")
    op.execute("""CREATE TABLE usage_sources_new (
        agent_kind TEXT NOT NULL,
        provider_session_id TEXT NOT NULL,
        work_session_id TEXT NOT NULL,
        log_path TEXT,
        executable TEXT,
        cursor_json TEXT NOT NULL DEFAULT '{}',
        state TEXT NOT NULL CHECK (state IN ('linked', 'read', 'rotated', 'unavailable',
                                             'unlinked')),
        detail TEXT NOT NULL DEFAULT '',
        is_complete INTEGER NOT NULL DEFAULT 0 CHECK (is_complete IN (0, 1)),
        conflicts INTEGER NOT NULL DEFAULT 0 CHECK (conflicts >= 0),
        updated_at_epoch_ms INTEGER NOT NULL,
        PRIMARY KEY (agent_kind, provider_session_id)
    ) STRICT""")
    op.execute("""INSERT INTO usage_sources_new (agent_kind, provider_session_id,
        work_session_id, log_path, executable, cursor_json, state, detail, is_complete,
        updated_at_epoch_ms)
        SELECT agent_kind, provider_session_id, work_session_id, log_path, executable,
        cursor_json, state, detail, is_complete, updated_at_epoch_ms FROM usage_sources""")
    op.execute("DROP TABLE usage_sources")
    op.execute("ALTER TABLE usage_sources_new RENAME TO usage_sources")
    op.execute("CREATE INDEX idx_usage_sources_session ON usage_sources(work_session_id)")


def downgrade() -> None:
    op.execute("DROP INDEX ux_usage_provider_request")
    for column in ("requests_known", "provider_request_key", "provider_session_id"):
        op.execute(f"ALTER TABLE token_usage_events DROP COLUMN {column}")
    op.execute("UPDATE usage_sources SET state = 'unavailable' WHERE state = 'rotated'")
    op.execute("ALTER TABLE usage_sources DROP COLUMN conflicts")
