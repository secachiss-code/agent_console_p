"""Capabilities that may open one optional E2 resource for a session."""

from __future__ import annotations

from enum import StrEnum


class FeatureName(StrEnum):
    """One E2 capability selected after E1 has published the project."""

    PTY = "pty"
    CLI = "cli"
    CLAUDE = "claude"
    CODEX = "codex"
    OPENCODE = "opencode"
    CURSOR = "cursor"
    MCP = "mcp"
    RESEARCH = "research"


__all__ = ["FeatureName"]
