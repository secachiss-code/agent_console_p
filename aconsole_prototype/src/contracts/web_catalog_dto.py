"""The sites and modes that the Web panel knows."""

from __future__ import annotations

import msgspec


class WebMode(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    """``documented``: the provider's own help names this mode for this kind of account."""
    id: str
    title: str
    documented: bool
    hint: str = ""


class WebProvider(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    id: str
    title: str
    url: str
    hosts: tuple[str, ...]
    """Where a saved link to a conversation may lead, subdomains included."""
    terms: str = ""
    """Why sending and taking the answer by itself needs a decision of a person here."""
    modes: tuple[WebMode, ...]


class WebCatalog(msgspec.Struct, frozen=True, kw_only=True, forbid_unknown_fields=True):
    providers: tuple[WebProvider, ...]


class WebModeCheck(msgspec.Struct, frozen=True, kw_only=True):
    """What a person saw in the account."""
    provider_id: str
    mode_id: str
    available: bool
    checked_at_ms: int
