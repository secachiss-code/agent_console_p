"""Alembic environment for the SQLCipher ``settings.db`` chain.

``upgrade(path, key, "0001")`` applies the registry revision. The same
revision number on ``migrations.state`` is the sessions chain.
"""

from infrastructure.persistence.migrations.settings.upgrade import migrated_settings, upgrade

__all__ = ["migrated_settings", "upgrade"]
