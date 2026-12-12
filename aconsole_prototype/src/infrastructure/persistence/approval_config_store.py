"""Keep approval settings and rules in ``system_settings``.

Both live in the settings database so they hold for every project of this
daemon; a rule's own scope narrows it to one project or session.
"""

from __future__ import annotations

from contextlib import closing
from time import time_ns

import msgspec

from domain.policies.approval_dto import ApprovalRule, ApprovalSettings
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery

_SETTINGS = "approval:settings"
_RULES = "approval:rules"
# Built once at import: msgspec crashes without the GIL when several threads
# inspect the same dataclass for the first time.
_SETTINGS_JSON = msgspec.json.Decoder(ApprovalSettings)
_RULES_JSON = msgspec.json.Decoder(tuple[ApprovalRule, ...])


def load_settings(settings: ProjectRegistryQuery) -> ApprovalSettings:
    raw = _read(settings, _SETTINGS)
    if raw is None:
        return ApprovalSettings()
    try:
        return _SETTINGS_JSON.decode(raw)
    except msgspec.DecodeError, msgspec.ValidationError:
        return ApprovalSettings()


def save_settings(settings: ProjectRegistryQuery, value: ApprovalSettings) -> None:
    _write(settings, _SETTINGS, msgspec.json.encode(value).decode())


def load_rules(settings: ProjectRegistryQuery) -> tuple[ApprovalRule, ...]:
    raw = _read(settings, _RULES)
    if raw is None:
        return ()
    try:
        return _RULES_JSON.decode(raw)
    except msgspec.DecodeError, msgspec.ValidationError:
        return ()


def save_rules(settings: ProjectRegistryQuery, rules: tuple[ApprovalRule, ...]) -> None:
    _write(settings, _RULES, msgspec.json.encode(rules).decode())


def _read(settings: ProjectRegistryQuery, key: str) -> str | None:
    with closing(settings.execute(
        "SELECT value_json FROM system_settings WHERE key = ?", (key,),
    )) as cursor:
        rows: list[tuple[object, ...]] = cursor.fetchall()
    value = rows[0][0] if rows else None
    return value if isinstance(value, str) else None


def _write(settings: ProjectRegistryQuery, key: str, value: str) -> None:
    settings.execute(
        """INSERT INTO system_settings (key, value_json, updated_at_epoch_ms) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json,
        rev = system_settings.rev + 1, updated_at_epoch_ms = excluded.updated_at_epoch_ms""",
        (key, value, time_ns() // 1_000_000),
    ).close()
