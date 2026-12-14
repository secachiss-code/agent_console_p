"""Keep approval settings and rules in ``system_settings``.

Both live in the settings database so they hold for every project of this
daemon; a rule's own scope narrows it to one project or session.
"""

from __future__ import annotations

import msgspec

from domain.policies.approval_dto import ApprovalRule, ApprovalSettings
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_SETTINGS = "approval:settings"
_RULES = "approval:rules"
# Built once at import: msgspec crashes without the GIL when several threads
# inspect the same dataclass for the first time.
_SETTINGS_JSON = msgspec.json.Decoder(ApprovalSettings)
_RULES_JSON = msgspec.json.Decoder(tuple[ApprovalRule, ...])


def load_settings(settings: ProjectRegistryQuery) -> ApprovalSettings:
    raw = read_value(settings, _SETTINGS)
    if raw is None:
        return ApprovalSettings()
    try:
        return _SETTINGS_JSON.decode(raw)
    except msgspec.DecodeError, msgspec.ValidationError:
        return ApprovalSettings()


def save_settings(settings: ProjectRegistryQuery, value: ApprovalSettings) -> None:
    write_value(settings, _SETTINGS, msgspec.json.encode(value).decode())


def load_rules(settings: ProjectRegistryQuery) -> tuple[ApprovalRule, ...]:
    raw = read_value(settings, _RULES)
    if raw is None:
        return ()
    try:
        return _RULES_JSON.decode(raw)
    except msgspec.DecodeError, msgspec.ValidationError:
        return ()


def save_rules(settings: ProjectRegistryQuery, rules: tuple[ApprovalRule, ...]) -> None:
    write_value(settings, _RULES, msgspec.json.encode(rules).decode())
