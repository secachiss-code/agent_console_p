"""Post-commit publication of one terminal approval result."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import TypeGuard

from application.use_cases.resolve_approval_dto import ApprovalResult

_PUBLISHER_METHODS = ("approval_resolved", "terminal", "publish", "emit", "audit")


async def invoke_publisher(publisher: object | None, result: ApprovalResult) -> None:
    """Call one terminal publisher after D21 committed the decision."""
    if publisher is None:
        return
    values: dict[str, object] = {
        "result": result,
        "approval": result,
        "event": result,
        "approval_id": result.approval_id,
    }
    for name in _PUBLISHER_METHODS:
        method = getattr(publisher, name, None)
        if _callable(method):
            await _call(method, values)
            return
    if _callable(publisher):
        await _call(publisher, values)


async def _call(method: Callable[..., object], values: dict[str, object]) -> None:
    try:
        signature = inspect.signature(method)
    except TypeError, ValueError:
        result = method(values["result"])
    else:
        parameters = tuple(
            parameter
            for parameter in signature.parameters.values()
            if parameter.kind
            not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        )
        if parameters and all(parameter.name in values for parameter in parameters):
            kwargs = {parameter.name: values[parameter.name] for parameter in parameters}
            result = method(**kwargs)
        else:
            result = method(values["result"])
    if _awaitable(result):
        _ = await result


def _callable(value: object) -> TypeGuard[Callable[..., object]]:
    return callable(value)


def _awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    return inspect.isawaitable(value)


__all__ = ["invoke_publisher"]
