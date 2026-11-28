"""Settings revision 0001: the encrypted registry.

This chain is ``settings.db``. The state contour has its own revision
``0001`` for sessions and handovers. Column types, defaults, CHECK, and
STRICT follow the Gate 2 settings DDL.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    _create_system_settings()
    _create_projects_registry()
    _create_agent_profiles()
    _create_runtime_targets()
    _create_quota_snapshots()


def downgrade() -> None:
    op.drop_table("quota_snapshots")
    op.drop_table("runtime_targets")
    op.drop_table("agent_profiles")
    op.drop_table("projects_registry")
    op.drop_table("system_settings")


def _create_system_settings() -> None:
    _ = op.create_table(
        "system_settings",
        sa.Column("key", sa.Text(), primary_key=True),
        sa.Column("rev", sa.Integer(), nullable=False, server_default=sa.text("1")),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )


def _create_projects_registry() -> None:
    _ = op.create_table(
        "projects_registry",
        sa.Column("project_id", sa.Text(), primary_key=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("root_path", sa.Text(), nullable=False, unique=True),
        sa.Column("state_db_path", sa.Text(), nullable=False),
        sa.Column(
            "detected_stacks_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "default_policy",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'ask'"),
        ),
        sa.Column(
            "is_active",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_opened_at_epoch_ms", sa.Integer(), nullable=False),
        sa.Column("created_at_epoch_ms", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "is_active IN (0, 1)",
            name="ck_projects_registry_is_active",
        ),
        sqlite_strict=True,
    )


def _create_agent_profiles() -> None:
    _ = op.create_table(
        "agent_profiles",
        sa.Column("agent_id", sa.Text(), primary_key=True),
        sa.Column("display_name", sa.Text(), nullable=False),
        sa.Column("command_path", sa.Text(), nullable=False),
        sa.Column("default_target_id", sa.Text(), nullable=False),
        sa.Column("default_model", sa.Text(), nullable=True),
        sa.Column("env_vars_encrypted", sa.BLOB(), nullable=True),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )


def _create_runtime_targets() -> None:
    _ = op.create_table(
        "runtime_targets",
        sa.Column("target_id", sa.Text(), primary_key=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("container_name", sa.Text(), nullable=True),
        sa.Column("isolated_home_path", sa.Text(), nullable=True),
        sa.Column("allow_network", sa.Integer(), nullable=False),
        sa.Column(
            "extra_flags_json",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.CheckConstraint(
            "kind IN ('podman', 'distrobox', 'bwrap', 'host')",
            name="ck_runtime_targets_kind",
        ),
        sa.CheckConstraint(
            "allow_network IN (0, 1)",
            name="ck_runtime_targets_allow_network",
        ),
        sqlite_strict=True,
    )


class _Real(sa.Float[float]):
    """DDL word REAL. ``sa.REAL()`` leaves the Python type parameter unknown."""

    __visit_name__: str = "REAL"


def _create_quota_snapshots() -> None:
    _ = op.create_table(
        "quota_snapshots",
        sa.Column("provider_id", sa.Text(), primary_key=True),
        sa.Column("window_kind", sa.Text(), primary_key=True),
        sa.Column("utilization_pct", _Real(), nullable=False),
        sa.Column("window_start_epoch_ms", sa.Integer(), nullable=True),
        sa.Column("resets_at_epoch_ms", sa.Integer(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("updated_at_epoch_ms", sa.Integer(), nullable=False),
        sqlite_strict=True,
    )
