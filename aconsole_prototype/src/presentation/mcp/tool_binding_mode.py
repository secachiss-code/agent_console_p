"""The five Lean MCP session modes shared by discovery and invocation."""

from __future__ import annotations

from enum import StrEnum


class McpMode(StrEnum):
    """One confirmed session mode; values match ``McpCatalog.MODES``."""

    CONCEPT = "concept"
    PLAN = "plan"
    EXECUTE = "execute"
    DEBUG = "debug"
    DIALOG = "dialog"

    concept = CONCEPT
    plan = PLAN
    execute = EXECUTE
    debug = DEBUG
    dialog = DIALOG


__all__ = ["McpMode"]
