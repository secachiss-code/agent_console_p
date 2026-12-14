"""Which modes a person found in the accounts; an account belongs to no project."""

from __future__ import annotations

import msgspec

from contracts.web_dto import WebModeCheck
from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_KEY = "web:checks"
_CHECKS = msgspec.json.Decoder(tuple[WebModeCheck, ...])


def load_checks(settings: ProjectRegistryQuery) -> dict[tuple[str, str], WebModeCheck]:
    raw = read_value(settings, _KEY)
    try:
        checks = _CHECKS.decode(raw) if raw is not None else ()
    except msgspec.DecodeError, msgspec.ValidationError:
        checks = ()
    return {(check.provider_id, check.mode_id): check for check in checks}


def save_check(
    settings: ProjectRegistryQuery, provider_id: str, mode_id: str, check: WebModeCheck | None,
) -> None:
    """``None`` forgets the mark."""
    checks = load_checks(settings)
    _ = checks.pop((provider_id, mode_id), None)
    if check is not None:
        checks[provider_id, mode_id] = check
    write_value(settings, _KEY, msgspec.json.encode(tuple(checks.values())).decode())
