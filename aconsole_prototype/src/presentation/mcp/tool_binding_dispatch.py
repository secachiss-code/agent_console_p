"""Invoke one MCP use case after the checked adapter accepts the call.

A handler may be a ready command callable, a callable spy, or an application
use-case object with an ``execute``/tool-specific method. The caller view is
passed as the principal; additional parameters are filled from the advertised
argument names. Missing fields and a foreign project are refused before the
handler runs.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Protocol

from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.policies.scope_policy import ScopePolicy
from presentation.mcp.tool_binding_errors import invalid, reject, unauthorized
from presentation.mcp.tool_protocol import ConfirmedCall

_MISSING = object()
_CALL_NAMES = frozenset({"call", "confirmed", "principal", "request", "session"})
_ARGUMENT_NAMES = frozenset({"args", "arguments", "params"})
_POSITIONAL = (
    inspect.Parameter.POSITIONAL_ONLY,
    inspect.Parameter.POSITIONAL_OR_KEYWORD,
)


class _Route(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def modes(self) -> tuple[str, ...]: ...

    @property
    def required(self) -> tuple[str, ...]: ...

    @property
    def methods(self) -> tuple[str, ...]: ...


def require_call(route: _Route, confirmed: ConfirmedCall, project_id: str | None) -> None:
    """Check mode, project, arguments, and the normalized path again."""
    mode = getattr(confirmed, "mode", None)
    if mode not in route.modes:
        reject(
            ErrorCode.METHOD_NOT_FOUND,
            ErrorCategory.VALIDATION,
            f"MCP tool '{route.name}' not found",
            "Call a tool name from this session's catalog",
            "visibility",
        )
    owned = getattr(confirmed, "project_id", None)
    if project_id is not None and owned != project_id:
        unauthorized(project_id)
    access = getattr(confirmed, "project_ids", None)
    if access is not None and owned not in access:
        unauthorized(owned)
    arguments = _arguments(confirmed)
    allowed = set(route.required)
    for key in arguments:
        if key not in allowed:
            invalid(route.name, f"Unexpected argument '{key}'")
    for key in route.required:
        if key not in arguments:
            invalid(route.name, f"Missing argument '{key}'")
    path = getattr(confirmed, "path", None)
    scope = tuple(getattr(confirmed, "scope", ()))
    if isinstance(path, str) and scope and not ScopePolicy.scope_contains(scope, (path,)):
        reject(
            ErrorCode.SCOPE_VIOLATION,
            ErrorCategory.DOMAIN,
            f"Path '{path}' is outside confirmed project '{owned}'",
            "Read a path inside the session scope",
            "scope",
        )


def invoke_use_case(use_case: object, route: _Route, confirmed: ConfirmedCall) -> object:
    """Call a ready handler or the matching use-case method."""
    target = _target(use_case, route)
    try:
        signature = inspect.signature(target)
    except (TypeError, ValueError):
        return target(confirmed)
    parameters = tuple(signature.parameters.values())
    if any(
        parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD)
        for parameter in parameters
    ):
        return target(confirmed)
    if len(parameters) == 1 and not _fillable(parameters[0], confirmed):
        return target(confirmed)
    keyword: dict[str, object] = {}
    positional: list[object] = []
    for parameter in parameters:
        value = _value_for(parameter, confirmed)
        if value is _MISSING:
            if parameter.default is not inspect.Parameter.empty:  # pyright: ignore[reportAny]
                continue
            if len(parameters) == 1:
                return target(confirmed)
            invalid(route.name, f"Missing argument '{parameter.name}'")
        if parameter.kind is parameter.POSITIONAL_ONLY:
            positional.append(value)
        else:
            keyword[parameter.name] = value
    return target(*positional, **keyword)


def _target(use_case: object, route: _Route) -> Callable[..., object]:
    if callable(use_case):
        return use_case
    for name in route.methods:
        candidate = getattr(use_case, name, None)
        if callable(candidate):
            return candidate
    raise ValueError(f"MCP tool '{route.name}' has no callable handler")


def _fillable(parameter: inspect.Parameter, confirmed: ConfirmedCall) -> bool:
    return _value_for(parameter, confirmed) is not _MISSING


def _value_for(parameter: inspect.Parameter, confirmed: ConfirmedCall) -> object:
    name = parameter.name
    if name in _CALL_NAMES:
        return confirmed
    if name in _ARGUMENT_NAMES:
        return _arguments(confirmed)
    if name == "project_id":
        return getattr(confirmed, "project_id", "")
    if name in {"root", "root_path"}:
        return getattr(confirmed, "root", "")
    if name == "scope":
        return getattr(confirmed, "scope", ())
    if name == "mode":
        return getattr(confirmed, "mode", "")
    if name in {"name", "tool", "tool_name"}:
        return getattr(confirmed, "name", "")
    arguments = _arguments(confirmed)
    if name == "path":
        path = getattr(confirmed, "path", None)
        return arguments.get("path") if path is None else path
    if name in arguments:
        value = arguments[name]
        if isinstance(value, str):
            return _coerce(value, parameter.annotation)  # pyright: ignore[reportAny]
        return value
    return _MISSING


def _arguments(confirmed: ConfirmedCall) -> Mapping[str, object]:
    arguments = getattr(confirmed, "arguments", None)
    if not isinstance(arguments, Mapping):
        return {}
    copied: dict[str, object] = {}
    for key, value in arguments.items():  # pyright: ignore[reportUnknownVariableType]
        if isinstance(key, str) and isinstance(value, str):
            copied[key] = value
    return copied


def _coerce(value: str, annotation: object) -> object:
    if annotation is int or annotation == "int":
        try:
            return int(value)
        except ValueError:
            return value
    if annotation is float or annotation == "float":
        try:
            return float(value)
        except ValueError:
            return value
    if annotation is bool or annotation == "bool":
        return value.lower() in {"1", "true", "yes", "on"}
    return value


__all__ = ["invoke_use_case", "require_call"]
