"""Invoke one registered binding either as a command callable or a use case."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Protocol

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

type _Result = object | Awaitable[object]
type _CommandHandler = Callable[[object, object], _Result]


class _Route(Protocol):
    @property
    def method(self) -> str: ...

    @property
    def arguments(self) -> Callable[[object], tuple[object, ...]]: ...

    @property
    def methods(self) -> tuple[str, ...]: ...


def command_handler(
    raw: object,
    route: _Route,
    project_id: str | None,
) -> _CommandHandler:
    def dispatch(principal: object, params: object) -> _Result:
        _guard_project(principal, params, project_id)
        target, direct = _target_and_mode(raw, route)
        if direct:
            return target(principal, params)
        return target(principal, *route.arguments(params))

    return dispatch


def _target_and_mode(
    raw: object,
    route: _Route,
) -> tuple[Callable[..., object], bool]:
    if callable(raw):
        if inspect.ismethod(raw) and raw.__name__ in route.methods:
            return raw, False
        if _takes_command_pair(raw):
            return raw, True
        return raw, False
    for name in route.methods:
        candidate = getattr(raw, name, None)
        if callable(candidate):
            return candidate, False
    raise ValueError(
        f"binding for '{route.method}' is neither callable nor an application handler"
    )


def _takes_command_pair(handler: Callable[..., object]) -> bool:
    try:
        signature = inspect.signature(handler)
    except (TypeError, ValueError):
        return True
    parameters = tuple(signature.parameters.values())
    if any(parameter.kind is parameter.VAR_POSITIONAL for parameter in parameters):
        return True
    positional = tuple(
        parameter
        for parameter in parameters
        if parameter.kind
        in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD)
    )
    return len(positional) == 2


def _guard_project(principal: object, params: object, project_id: str | None) -> None:
    owned = getattr(principal, "project_id", None)
    requested = getattr(params, "project_id", None)
    if project_id is not None and owned != project_id:
        _unauthorized(project_id)
    if isinstance(requested, str) and owned != requested:
        _unauthorized(requested)


def _unauthorized(project_id: str) -> None:
    raise AconsoleError(
        code=ErrorCode.INGEST_UNAUTHORIZED,
        category=ErrorCategory.SECURITY,
        message=f"principal cannot use commands for project {project_id}",
        details={"check": "project", "project_id": project_id},
    )


__all__ = ["command_handler"]
