"""How the companion and agents may use the browser accounts; shared by every project."""

from __future__ import annotations

import msgspec

from infrastructure.persistence.project_registry_store import ProjectRegistryQuery
from infrastructure.persistence.system_settings_store import read_value, write_value

_KEY = "web:settings"
AGENT_POLICIES = ("session", "free")


class WebSettings(msgspec.Struct, frozen=True, kw_only=True):
    auto: dict[str, bool] = msgspec.field(default_factory=dict)
    """Per site: send and take the answer without a click. A site not named uses its default."""
    agents: str = "session"


_DECODER = msgspec.json.Decoder(WebSettings)


def load_web_settings(settings: ProjectRegistryQuery) -> WebSettings:
    raw = read_value(settings, _KEY)
    try:
        found = _DECODER.decode(raw) if raw is not None else WebSettings()
    except msgspec.DecodeError, msgspec.ValidationError:
        found = WebSettings()
    if found.agents not in AGENT_POLICIES:
        found = msgspec.structs.replace(found, agents="session")
    return found


def save_web_settings(settings: ProjectRegistryQuery, value: WebSettings) -> None:
    write_value(settings, _KEY, msgspec.json.encode(value).decode())
