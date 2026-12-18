"""State revision 0023: what is known about the prompt cache of each provider request.

``cache_request_diagnostics`` is kept apart from the usage ledger: one row
explains one request of ``token_usage_events`` (same project, agent and
provider request key) and never holds its tokens, so a report cannot count
them twice. It holds the time since the previous request of the same provider
session, events seen in the log before it (compaction, other tools, model,
effort or configuration, a resumed session, warming), the cache write by
lifetime when the provider splits it, and the likely cause of a lost cache
with its origin: ``provider`` (a provider diagnosis), ``observed`` (an event of
the log), ``inferred`` (from the gap or the first request) or ``unknown``.
Hashes of the levels of a prompt AConsole built itself are optional: a native
CLI builds its own prompt. No prompt text is stored.

``context_deliveries.unchanged`` marks a project answer that came back as
``unchanged`` because the agent already had it (a conditional read).
"""

from alembic import op

revision: str = "0023"
down_revision: str = "0022"
branch_labels = None
depends_on = None

_FLAG = "INTEGER NOT NULL DEFAULT 0 CHECK ({0} IN (0, 1))"


def upgrade() -> None:
    flags = ",\n        ".join(
        f"{name} {_FLAG.format(name)}" for name in (
            "model_changed", "tools_changed", "compacted", "resumed", "config_changed",
            "effort_changed", "warming"))
    op.execute(f"""CREATE TABLE cache_request_diagnostics (
        project_id TEXT NOT NULL,
        agent_kind TEXT NOT NULL,
        provider_request_key TEXT NOT NULL,
        event_id TEXT,
        work_session_id TEXT,
        provider_session_id TEXT,
        profile_id TEXT,
        model_name TEXT NOT NULL DEFAULT 'unknown',
        observed_at_ms INTEGER,
        request_start_ms INTEGER,
        response_end_ms INTEGER,
        gap_ms INTEGER CHECK (gap_ms IS NULL OR gap_ms >= 0),
        duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
        context_generation INTEGER,
        effort TEXT,
        tools_hash TEXT,
        system_hash TEXT,
        project_hash TEXT,
        module_hash TEXT,
        session_hash TEXT,
        hash_source TEXT,
        {flags},
        cache_write_5m INTEGER,
        cache_write_1h INTEGER,
        cache_write_30m INTEGER,
        cache_write_12h INTEGER,
        requested_ttl TEXT,
        observed_ttl TEXT,
        metric_source TEXT NOT NULL,
        cause_code TEXT NOT NULL DEFAULT 'unknown',
        cause_origin TEXT NOT NULL DEFAULT 'unknown'
            CHECK (cause_origin IN ('provider', 'observed', 'inferred', 'unknown')),
        comparison_ref TEXT,
        coverage TEXT NOT NULL DEFAULT 'complete',
        PRIMARY KEY (project_id, agent_kind, provider_request_key)
    ) STRICT""")
    op.execute("""CREATE INDEX idx_cache_diag_time
        ON cache_request_diagnostics(project_id, observed_at_ms)""")
    op.execute("""CREATE INDEX idx_cache_diag_session
        ON cache_request_diagnostics(agent_kind, provider_session_id, observed_at_ms)""")
    op.execute("CREATE INDEX idx_cache_diag_model ON cache_request_diagnostics(model_name)")
    op.execute("""ALTER TABLE context_deliveries ADD COLUMN unchanged INTEGER NOT NULL DEFAULT 0
        CHECK (unchanged IN (0, 1))""")


def downgrade() -> None:
    op.execute("ALTER TABLE context_deliveries DROP COLUMN unchanged")
    op.execute("DROP TABLE cache_request_diagnostics")
