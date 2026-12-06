"""Bind Lean MCP tool names to application use cases.

The table in :mod:`tool_binding_routes` mirrors :class:`McpCatalog` once. Mode
filtering uses the same matrix as discovery. ``register_mcp`` installs only the
names advertised to that mode and wraps each handler with the checked adapter,
so a hidden or unknown name never reaches a use case. ``validate_mcp`` proves
that the advertised and executable name sets are equal.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from contracts.mcp_catalog import McpCatalog
from contracts.mcp_dto import McpToolSpec
from presentation.mcp.mode_catalog import ModeCatalog
from presentation.mcp.tool_binding_dispatch import invoke_use_case, require_call
from presentation.mcp.tool_binding_registry import (
    McpBindingError,
    McpBindingRegistry,
    McpMode,
)
from presentation.mcp.tool_binding_routes import (
    MCP_BINDINGS,
    MCP_TOOL_BINDINGS,
    MCP_TOOL_NAMES,
    TOOL_BINDINGS,
    McpToolBinding,
    route_for,
)
from presentation.mcp.tool_protocol import ConfirmedCall
from presentation.mcp.tool_router import ToolRouter


def checked_command_adapter(
    tool: McpToolSpec | str,
    use_case: object,
    *,
    project_id: str | None = None,
) -> Callable[[ConfirmedCall], object]:
    """Wrap one use case with the mode, project, and argument checks."""
    route = route_for(tool)
    if use_case is None:
        raise McpBindingError(f"MCP tool '{route.name}' has no use case")
    if not callable(use_case) and not _has_method(use_case, route):
        raise McpBindingError(f"MCP tool '{route.name}' has no callable handler")

    def dispatch(confirmed: ConfirmedCall) -> object:
        require_call(route, confirmed, project_id)
        return invoke_use_case(use_case, route, confirmed)

    return dispatch


def register_mcp(
    bindings: McpBindingRegistry,
    mode: McpMode | str,
    *,
    expected: Iterable[str] | None = None,
) -> None:
    """Install every tool visible in ``mode`` once, or raise before changes."""
    registry = _as_registry(bindings)
    selected = _mode_text(mode)
    visible = ModeCatalog().for_mode(selected)
    wanted = tuple(visible) if expected is None else tuple(expected)
    _validate_table()
    if wanted != visible:
        raise McpBindingError(
            "MCP catalog mismatch: "
            + f"advertised={visible}, expected={wanted}"
        )
    resolved: list[tuple[McpToolBinding, object]] = []
    missing: list[str] = []
    for name in visible:
        route = MCP_BINDINGS[name]
        handler = _find_handler(registry, route)
        if handler is None:
            missing.append(name)
        else:
            resolved.append((route, handler))
    if missing:
        raise McpBindingError(f"MCP tools have no handler: {tuple(missing)}")
    present = set(registry.methods)
    for route, handler in resolved:
        if route.name in present:
            continue
        registry.register(
            route.name,
            checked_command_adapter(route.name, handler, project_id=registry.project_id),
        )


def validate_mcp(
    bindings: McpBindingRegistry | ToolRouter,
    mode: McpMode | str,
    *,
    expected: Iterable[str] | None = None,
) -> tuple[str, ...]:
    """Return the mode names after proving the router has exactly those names."""
    router = _as_router(bindings)
    selected = _mode_text(mode)
    visible = ModeCatalog().for_mode(selected)
    wanted = tuple(visible) if expected is None else tuple(expected)
    if wanted != visible:
        raise McpBindingError(
            "MCP catalog mismatch: "
            + f"advertised={visible}, expected={wanted}"
        )
    present = router.methods
    missing = tuple(name for name in wanted if name not in present)
    outside = tuple(name for name in present if name not in wanted)
    duplicated = len(present) != len(set(present))
    if missing or outside or duplicated:
        raise McpBindingError(
            "MCP tool table mismatch: "
            + f"missing={missing}, outside_mode={outside}, duplicate={duplicated}"
        )
    return wanted


def _find_handler(
    registry: McpBindingRegistry,
    route: McpToolBinding,
) -> object | None:
    for key in route.keys:
        if key in registry.handlers:
            return registry.handlers[key]
    return None


def _has_method(use_case: object, route: McpToolBinding) -> bool:
    return any(callable(getattr(use_case, name, None)) for name in route.methods)


def _validate_table() -> None:
    names = tuple(row.name for row in TOOL_BINDINGS)
    catalog = tuple(tool.name for tool in McpCatalog.TOOLS)
    if names != catalog or len(names) != len(set(names)):
        raise McpBindingError(
            f"MCP binding table does not match the catalog: table={names}, catalog={catalog}"
        )
    for row, tool in zip(TOOL_BINDINGS, McpCatalog.TOOLS, strict=True):
        if row.modes != tool.modes or row.required != tool.required:
            raise McpBindingError(f"MCP binding table drifted for '{tool.name}'")
        if len(row.keys) != len(set(row.keys)):
            raise McpBindingError(f"MCP binding keys are not unique for '{tool.name}'")


def _as_registry(value: object) -> McpBindingRegistry:
    if isinstance(value, McpBindingRegistry):
        return value
    if isinstance(value, Mapping):
        handlers: dict[str, object] = {}
        for key, handler in value.items():  # pyright: ignore[reportUnknownVariableType]
            if not isinstance(key, str) or not key:
                raise McpBindingError("MCP binding names must be non-empty strings")
            handlers[key] = handler
        return McpBindingRegistry(handlers)
    raise TypeError("register_mcp needs McpBindingRegistry or a handler mapping")


def _as_router(value: object) -> ToolRouter:
    if isinstance(value, ToolRouter):
        return value
    if isinstance(value, McpBindingRegistry):
        return value.router
    raise TypeError("validate_mcp needs McpBindingRegistry or ToolRouter")


def _mode_text(value: object) -> str:
    if isinstance(value, str) and value in McpCatalog.MODES:
        return value
    raise McpBindingError(f"unknown MCP mode '{value}'")


assert_mcp = validate_mcp
register_tools = register_mcp
validate_mcp_bindings = validate_mcp
validate_tool_bindings = validate_mcp

__all__ = [
    "MCP_BINDINGS",
    "MCP_TOOL_BINDINGS",
    "MCP_TOOL_NAMES",
    "TOOL_BINDINGS",
    "McpBindingError",
    "McpBindingRegistry",
    "McpMode",
    "McpToolBinding",
    "assert_mcp",
    "checked_command_adapter",
    "register_mcp",
    "register_tools",
    "validate_mcp",
    "validate_mcp_bindings",
    "validate_tool_bindings",
]
