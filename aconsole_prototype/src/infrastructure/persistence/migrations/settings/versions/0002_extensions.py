"""Settings revision 0002: installed extensions, their operations, project checks.

``extension_packages`` names the active package of each extension by hash; the
files live in the AConsole data folder. ``extension_operations`` keeps the last
operation, so an error survives a reload of the page and an operation that the
daemon did not finish can be reported as interrupted.
"""

from __future__ import annotations

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.execute("""CREATE TABLE extension_packages (
        extension_id TEXT PRIMARY KEY,
        package_sha256 TEXT NOT NULL,
        manifest_json TEXT NOT NULL,
        installed_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""CREATE TABLE extension_operations (
        extension_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL CHECK(kind IN ('install', 'update', 'uninstall')),
        state TEXT NOT NULL CHECK(state IN ('running', 'done', 'failed')),
        error TEXT NOT NULL DEFAULT '',
        updated_at_epoch_ms INTEGER NOT NULL
    ) STRICT""")
    op.execute("""CREATE TABLE project_checks (
        project_id TEXT NOT NULL,
        extension_id TEXT NOT NULL,
        check_id TEXT NOT NULL,
        is_enabled INTEGER NOT NULL CHECK(is_enabled IN (0, 1)),
        settings_json TEXT NOT NULL DEFAULT '{}',
        PRIMARY KEY (project_id, extension_id, check_id)
    ) STRICT""")


def downgrade() -> None:
    for table in ("project_checks", "extension_operations", "extension_packages"):
        op.drop_table(table)
