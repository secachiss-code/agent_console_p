"""Guard one MCP tools/call, then dispatch the handler.

The mode is read from the confirmed session and compared with the T08 matrix
(``ModeCatalog.argument_names``, the index of ``for_mode``). A name absent
from that matrix raises ``METHOD_NOT_FOUND``.
``ErrorCode`` has no ``METHOD_NOT_ALLOWED``; the card's ``method_not_allowed()``
is this code, and a hidden name gets the same response as an unknown name.

A visible name continues in order: arguments (``INVALID_PARAMS``), resource
scope (``SCOPE_VIOLATION``), then the handler. The scope check receives the
normalized path and the confirmed project context. The handler is called only
after both checks and receives that context. T12 binds handlers with
``register``; ``call`` runs this guard before dispatch.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import NoReturn, TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from core.tools.path_sanitizer import PathSanitizer
from domain.policies.scope_policy import ScopePolicy
from presentation.mcp.mode_catalog import ModeCatalog
from presentation.mcp.tool_protocol import ConfirmedCall, ConfirmedSession


@dataclass(frozen=True, slots=True)
class _Call:
    project_id: str
    mode: str
    root: str
    scope: tuple[str, ...]
    name: str
    arguments: Mapping[str, str]
    path: str | None


class ToolRouter:
    """Admit a tools/call through visibility, arguments, and scope."""

    def __init__(self, catalog: ModeCatalog | None = None) -> None:
        self._catalog: ModeCatalog = ModeCatalog() if catalog is None else catalog
        self._handlers: dict[str, Callable[[ConfirmedCall], object]] = {}

    def register(self, name: str, handler: Callable[[ConfirmedCall], object]) -> None:
        """Store the handler ``call`` dispatches after the guard."""
        self._handlers[name] = handler

    @property
    def methods(self) -> tuple[str, ...]:
        """Registered tool names, in registration order."""
        return tuple(self._handlers)

    @property
    def names(self) -> tuple[str, ...]:
        """Alias for :attr:`methods`."""
        return self.methods

    def guard(self, session: ConfirmedSession, name: str, arguments: object) -> ConfirmedCall:
        """Check visibility, then arguments, then scope."""
        mode = session.mode
        required = self._catalog.argument_names(mode, name)
        if required is None:
            _not_found(name)
        validated = _arguments(name, arguments, required)
        confirmed = _Call(
            project_id=session.project_id,
            mode=mode,
            root=session.root,
            scope=tuple(session.scope),
            name=name,
            arguments=validated,
            path=None,
        )
        raw_path = validated.get("path")
        if raw_path is None:
            return confirmed
        normalized = _normalize(confirmed.root, raw_path)
        _require_scope(normalized, confirmed)
        return replace(
            confirmed,
            arguments={**validated, "path": normalized},
            path=normalized,
        )

    def call(self, session: ConfirmedSession, name: str, arguments: object) -> object:
        """Dispatch the registered handler after ``guard``."""
        confirmed = self.guard(session, name, arguments)
        handler = self._handlers.get(confirmed.name)
        if handler is None:
            _reject(
                ErrorCode.METHOD_NOT_FOUND,
                ErrorCategory.VALIDATION,
                f"MCP tool '{confirmed.name}' not found",
                "Bind a handler before calling the tool",
                "dispatch",
            )
        return handler(confirmed)


def _normalize(root: str, raw: str) -> str:
    try:
        return PathSanitizer.within_root(root, raw)
    except AconsoleError as error:
        if error.code != ErrorCode.SCOPE_VIOLATION:
            raise
        _reject(
            ErrorCode.SCOPE_VIOLATION,
            error.category,
            error.message,
            error.hint or "Keep the path inside the confirmed project",
            "scope",
        )


def _require_scope(normalized_path: str, project: _Call) -> None:
    """Reject a normalized path outside the confirmed project scope."""
    if project.scope and ScopePolicy.scope_contains(project.scope, (normalized_path,)):
        return
    _reject(
        ErrorCode.SCOPE_VIOLATION,
        ErrorCategory.DOMAIN,
        f"Path '{normalized_path}' is outside confirmed project '{project.project_id}'",
        "Read a path inside the session scope",
        "scope",
    )


def _arguments(name: str, arguments: object, required: tuple[str, ...]) -> dict[str, str]:
    if not _is_object(arguments):
        _invalid(name, "Arguments must be an object")
    allowed = set(required)
    validated: dict[str, str] = {}
    for key, value in arguments.items():
        if key not in allowed:
            _invalid(name, f"Unexpected argument '{key}'")
        if not isinstance(value, str):
            _invalid(name, f"Argument '{key}' must be a string")
        validated[key] = value
    for key in required:
        if key not in validated:
            _invalid(name, f"Missing argument '{key}'")
    return validated


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _not_found(name: str) -> NoReturn:
    _reject(
        ErrorCode.METHOD_NOT_FOUND,
        ErrorCategory.VALIDATION,
        f"MCP tool '{name}' not found",
        "Call a tool name from this session's catalog",
        "visibility",
    )


def _invalid(name: str, message: str) -> NoReturn:
    _reject(
        ErrorCode.INVALID_PARAMS,
        ErrorCategory.VALIDATION,
        f"MCP tool '{name}': {message}",
        "Send the arguments advertised for this tool",
        "arguments",
    )


def _reject(
    code: ErrorCode,
    category: ErrorCategory,
    message: str,
    hint: str,
    check: str,
) -> NoReturn:
    raise AconsoleError(
        code=code,
        category=category,
        message=message,
        hint=hint,
        details={"check": check},
    )
