from __future__ import annotations

import msgspec


class McpToolSpec(msgspec.Struct, frozen=True, kw_only=True):
    name: str
    description: str
    modes: tuple[str, ...]
    required: tuple[str, ...]
