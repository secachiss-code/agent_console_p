"""State revision 0022: the size of every project answer AConsole delivered to an agent.

One row is one answer of the project methods (findings, file context, status,
runs) in the bytes the agent received, with its detail (``compact`` or
``full``) and whether it was shortened. It is kept apart from provider token
usage: an answer is not a request, and its share of the model's input is not
known.
"""

from alembic import op

revision: str = "0022"
down_revision: str = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE context_deliveries (
        id TEXT PRIMARY KEY,
        work_session_id TEXT NOT NULL,
        tool TEXT NOT NULL,
        mode TEXT NOT NULL CHECK (mode IN ('compact', 'full')),
        bytes INTEGER NOT NULL CHECK (bytes >= 0),
        truncated INTEGER NOT NULL CHECK (truncated IN (0, 1)),
        at_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("CREATE INDEX idx_context_deliveries_time ON context_deliveries(at_ms)")
    op.execute(
        "CREATE INDEX idx_context_deliveries_session ON context_deliveries(work_session_id, at_ms)")


def downgrade() -> None:
    op.execute("DROP TABLE context_deliveries")
