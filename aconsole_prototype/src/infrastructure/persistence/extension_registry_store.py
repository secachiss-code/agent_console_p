"""Installed extensions, their last operation and project checks in ``settings.db``."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from time import time_ns
from typing import final

import msgspec
import sqlcipher3

from application.interfaces.outbound.extension_store_protocol import (
    ExtensionOperation,
    InstalledExtension,
    OperationKind,
    OperationState,
    ProjectCheck,
)
from contracts.extension_dto import ExtensionManifest

_MANIFEST = msgspec.json.Decoder(ExtensionManifest)
_SETTINGS = msgspec.json.Decoder(dict[str, str | int | bool])
_OPERATION = msgspec.json.Decoder(ExtensionOperation)


@final
class ExtensionRegistryStore:
    """Every write is one short transaction: the settings connection is shared."""

    def __init__(
        self, connection: Callable[[], sqlite3.Connection | sqlcipher3.Connection],
    ) -> None:
        self._connection = connection

    def installed(self) -> dict[str, InstalledExtension]:
        rows = self._rows("""SELECT extension_id, package_sha256, manifest_json,
            installed_at_epoch_ms FROM extension_packages ORDER BY extension_id""")
        return {str(ident): InstalledExtension(str(sha), _MANIFEST.decode(str(manifest)),
                                               _int(at))
                for ident, sha, manifest, at in rows}

    def activate(self, sha256: str, manifest: ExtensionManifest) -> None:
        self._write(
            """INSERT INTO extension_packages VALUES (?, ?, ?, ?) ON CONFLICT(extension_id)
            DO UPDATE SET package_sha256 = excluded.package_sha256,
            manifest_json = excluded.manifest_json,
            installed_at_epoch_ms = excluded.installed_at_epoch_ms""",
            manifest.id, sha256, msgspec.json.encode(manifest).decode(), _now())

    def remove(self, extension_id: str) -> None:
        """Forget the package. Project settings stay, switched off."""
        with self._connection() as connection:
            connection.execute("UPDATE project_checks SET is_enabled = 0 WHERE extension_id = ?",
                               (extension_id,)).close()
            connection.execute("DELETE FROM extension_packages WHERE extension_id = ?",
                               (extension_id,)).close()

    def operations(self) -> dict[str, ExtensionOperation]:
        rows = self._rows("""SELECT extension_id, json_object('extension_id', extension_id,
            'kind', kind, 'state', state, 'error', error, 'updated_at_ms', updated_at_epoch_ms)
            FROM extension_operations""")
        return {str(ident): _OPERATION.decode(str(value)) for ident, value in rows}

    def record(self, extension_id: str, kind: OperationKind, state: OperationState,
               error: str = "") -> None:
        self._write(
            """INSERT INTO extension_operations VALUES (?, ?, ?, ?, ?) ON CONFLICT(extension_id)
            DO UPDATE SET kind = excluded.kind, state = excluded.state, error = excluded.error,
            updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
            extension_id, kind, state, error, _now())

    def interrupt(self) -> None:
        """Close what the previous daemon left running."""
        self._write("""UPDATE extension_operations SET state = 'failed',
            error = 'AConsole stopped before the operation finished' WHERE state = 'running'""")

    def checks(self, project_id: str | None = None) -> tuple[ProjectCheck, ...]:
        rows = self._rows(
            """SELECT project_id, extension_id, check_id, is_enabled, settings_json
            FROM project_checks WHERE ? IN ('', project_id)
            ORDER BY extension_id, check_id""", project_id or "")
        return tuple(ProjectCheck(str(project), str(extension), str(check), enabled == 1,
                                  _SETTINGS.decode(str(settings)))
                     for project, extension, check, enabled, settings in rows)

    def save_check(self, check: ProjectCheck) -> None:
        self._write(
            """INSERT INTO project_checks VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(project_id, extension_id, check_id) DO UPDATE SET
            is_enabled = excluded.is_enabled, settings_json = excluded.settings_json""",
            check.project_id, check.extension_id, check.check_id, int(check.enabled),
            msgspec.json.encode(check.settings, order="sorted").decode())

    def _rows(self, query: str, *params: str) -> list[tuple[object, ...]]:
        with closing(self._connection().execute(query, params)) as cursor:
            rows: list[tuple[object, ...]] = cursor.fetchall()
        return rows

    def _write(self, query: str, *params: str | int) -> None:
        with self._connection() as connection:
            connection.execute(query, params).close()


def _int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _now() -> int:
    return time_ns() // 1_000_000
