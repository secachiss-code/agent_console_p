"""Handler registry keyed by Lean MCP tool name.

The registry mirrors :class:`CommandBindings` from the RPC side. A caller may
supply the confirmed project and a default mode, a handler mapping keyed by the
tool name or by the application use-case name, and the router that receives the
checked adapters. ``register_mcp`` remains the only function that installs the
catalog into the router.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping

from contracts.mcp_catalog import McpCatalog
from presentation.mcp.tool_binding_mode import McpMode
from presentation.mcp.tool_protocol import ConfirmedCall, ConfirmedSession
from presentation.mcp.tool_router import ToolRouter


class _McpBindingError(ValueError):
    """The MCP handler table cannot be installed as requested."""


McpBindingError = _McpBindingError


class McpBindingRegistry:
    """MCP handlers, their router, and the confirmed project barrier."""

    def __init__(
        self,
        *args: object,
        router: ToolRouter | None = None,
        handlers: Mapping[str, object] | None = None,
        bindings: Mapping[str, object] | None = None,
        project_id: str | None = None,
        mode: McpMode | str | None = None,
        **named: object,
    ) -> None:
        found_router = router
        supplied: list[object] = []
        if handlers is not None:
            supplied.append(handlers)
        if bindings is not None:
            supplied.append(bindings)
        for value in args:
            if isinstance(value, ToolRouter):
                if found_router is not None:
                    raise McpBindingError("router supplied twice")
                found_router = value
            elif value is not None:
                supplied.append(value)
        if len(supplied) > 1:
            raise McpBindingError("handler mapping supplied twice")
        merged = _copy_handlers(supplied[0] if supplied else None)
        for key, handler in named.items():
            if key in merged:
                raise McpBindingError(f"duplicate MCP binding '{key}'")
            merged[key] = handler
        self.handlers: dict[str, object] = merged
        self._router: ToolRouter = ToolRouter() if found_router is None else found_router
        self.project_id: str | None = project_id
        self.mode: str | None = None if mode is None else _mode_text(mode)

    @property
    def router(self) -> ToolRouter:
        """The router that receives checked tool adapters."""
        return self._router

    @property
    def methods(self) -> tuple[str, ...]:
        """Registered tool names, in registration order."""
        return self._router.methods

    @property
    def names(self) -> tuple[str, ...]:
        """Alias for :attr:`methods`."""
        return self.methods

    def register(self, name: str, handler: Callable[[ConfirmedCall], object]) -> None:
        """Delegate one adapter registration to the router."""
        self._router.register(name, handler)

    def call(
        self,
        session: ConfirmedSession,
        name: str,
        arguments: object,
    ) -> object:
        """Dispatch one tools/call through the router guard."""
        return self._router.call(session, name, arguments)

    def has(self, name: str) -> bool:
        """Whether a handler or a registered adapter uses ``name``."""
        return name in self.handlers or name in self._router.methods

    def get(self, name: str, default: object = None) -> object:
        """Return one handler without raising a missing key."""
        return self.handlers.get(name, default)

    def __getitem__(self, name: str) -> object:
        return self.handlers[name]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and name in self.handlers

    def __iter__(self) -> Iterator[str]:
        return iter(self.handlers)

    def __len__(self) -> int:
        return len(self.handlers)


def _copy_handlers(value: object) -> dict[str, object]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise TypeError("MCP bindings must be a mapping of names to handlers")
    copied: dict[str, object] = {}
    for key, handler in value.items():  # pyright: ignore[reportUnknownVariableType]
        if not isinstance(key, str) or not key:
            raise McpBindingError("MCP binding names must be non-empty strings")
        copied[key] = handler
    return copied


def _mode_text(value: object) -> str:
    if isinstance(value, str) and value in McpCatalog.MODES:
        return value
    raise McpBindingError(f"unknown MCP mode '{value}'")


__all__ = [
    "McpBindingError",
    "McpBindingRegistry",
    "McpMode",
]
