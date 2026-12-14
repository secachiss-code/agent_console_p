"""The sites and the portable skills that come with AConsole."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import final

import msgspec

from contracts.web_dto import WebCatalog, WebMode, WebProvider, WebSkill

_HERE = Path(__file__).parent


@final
class WebAccountCatalog:
    def __init__(self, folder: Path = _HERE) -> None:
        catalog = msgspec.toml.decode((folder / "providers.toml").read_bytes(), type=WebCatalog)
        self.providers: dict[str, WebProvider] = {item.id: item for item in catalog.providers}
        self.skills: dict[str, WebSkill] = {
            path.parent.name: read_skill(path)
            for path in sorted((folder / "skills").glob("*/SKILL.md"))}

    def mode(self, provider_id: str, mode_id: str) -> WebMode | None:
        provider = self.providers.get(provider_id)
        modes = provider.modes if provider is not None else ()
        return next((mode for mode in modes if mode.id == mode_id), None)


def read_skill(path: Path) -> WebSkill:
    """Split ``SKILL.md`` into its header and text; the version is the hash of the file."""
    raw = path.read_bytes()
    _, head, body = raw.decode().split("---\n", 2)
    fields = dict(line.split(": ", 1) for line in head.splitlines() if ": " in line)
    body = body.strip()
    if fields.get("name") != path.parent.name or not body.startswith("# "):
        raise ValueError(f"The skill {path} needs its folder name and a heading")
    return WebSkill(
        id=path.parent.name, title=body.splitlines()[0][2:].strip(),
        description=fields["description"], version=hashlib.sha256(raw).hexdigest()[:12], body=body)
