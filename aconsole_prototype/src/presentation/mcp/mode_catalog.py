"""Filter one MCP registry by the session mode.

Advertising and later call checks share ``McpCatalog``. A mode keeps every
tool whose ``modes`` include it, in registry order. The JSON document and
the UTF-8 encoding are the same ones ``McpCatalog`` uses for the catalog
sent to the client.
"""

from __future__ import annotations

from typing import Protocol

from contracts.mcp_catalog import McpCatalog
from contracts.mcp_dto import McpToolSpec


class _SessionView(Protocol):
    @property
    def mode(self) -> str: ...


class ModeCatalog:
    """Names, input schemas, and encoded size of one mode's catalog."""

    def __init__(self, tools: tuple[McpToolSpec, ...] | None = None) -> None:
        self._tools: tuple[McpToolSpec, ...] = McpCatalog.TOOLS if tools is None else tools
        self._required: dict[str, dict[str, tuple[str, ...]]] = {}
        modes: set[str] = set()
        for tool in self._tools:
            modes.update(tool.modes)
        for mode in modes:
            self._required[mode] = {spec.name: spec.required for spec in self._select(mode)}

    def for_mode(self, mode: str) -> tuple[str, ...]:
        """Return visible tool names in registry order."""
        return tuple(tool.name for tool in self._select(mode))

    def argument_names(self, mode: str, name: str) -> tuple[str, ...] | None:
        """Return required argument names when ``name`` is visible in ``mode``."""
        found = self._required.get(mode)
        if found is None:
            return None
        return found.get(name)

    def for_session(self, session: _SessionView) -> tuple[str, ...]:
        """Return the names advertised to this session. Mode comes from the session."""
        return self.for_mode(session.mode)

    def schemas(self, mode: str) -> tuple[dict[str, object], ...]:
        """Return input schemas in the same order as ``for_mode``."""
        return tuple(McpCatalog.input_schema(tool) for tool in self._select(mode))

    def encoded(self, mode: str) -> bytes:
        """Return the UTF-8 payload the client receives for this mode."""
        return McpCatalog.encode(McpCatalog.document(self._select(mode), (mode,)))

    def encoded_size(self, mode: str) -> int:
        """Return ``len`` of the UTF-8 payload bytes."""
        return len(self.encoded(mode))

    def _select(self, mode: str) -> tuple[McpToolSpec, ...]:
        return tuple(tool for tool in self._tools if mode in tool.modes)
