"""Adapt T07 to the D21 write shape and to simple async decision callables."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import TypeGuard

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from domain.enums.domain_enums import ApprovalDecision

_WRITER_METHODS = ("decide", "decision", "resolve_once", "record", "save", "write")


class _RepositoryWriter:
    """Bind D21's ``decide_async`` to the T07 writer shape."""

    def __init__(self, repository: object, writer: object) -> None:
        self._repository: object = repository
        self._writer: object = writer

    async def decide(
        self,
        session_id: str,
        approval_id: str,
        nonce: str,
        decision: ApprovalDecision,
        now_ms: int,
    ) -> object:
        method = getattr(self._repository, "decide_async", None)
        if not callable(method):
            raise TypeError("repository must provide decide_async")
        result = method(
            self._writer,
            session_id,
            approval_id,
            nonce,
            decision,
            now_ms,
        )
        return await _resolve(result)


def bind_repository(repository: object, writer: object) -> object:
    """Return an adapter for a D21 repository and its writer thread."""
    if callable(getattr(repository, "decide_async", None)):
        return _RepositoryWriter(repository, writer)
    return repository


async def invoke_writer(
    writer: object | None,
    *,
    project_id: str,
    session_id: str,
    tab_id: str,
    event_id: str,
    approval_id: str,
    nonce: str,
    decision: ApprovalDecision,
    now_ms: int,
) -> object:
    if writer is None:
        return None
    values: dict[str, object] = {
        "project_id": project_id,
        "session_id": session_id,
        "tab_id": tab_id,
        "event_id": event_id,
        "approval_id": approval_id,
        "nonce": nonce,
        "decision": decision,
        "choice": decision,
        "response": decision,
        "now_ms": now_ms,
        "now_epoch_ms": now_ms,
    }
    for name in _WRITER_METHODS:
        method = getattr(writer, name, None)
        if _callable(method):
            return await _call(method, values)
    if _callable(writer):
        return await _call(writer, values)
    raise AconsoleError(
        code=ErrorCode.POLICY_UNSUPPORTED,
        category=ErrorCategory.INFRA,
        message="approval decision writer is not available",
        hint="Bind T07 to the D21 approval repository",
        details={"check": "writer"},
    )


async def _call(method: Callable[..., object], values: dict[str, object]) -> object:
    try:
        signature = inspect.signature(method)
    except TypeError, ValueError:
        return await _resolve(method(values["approval_id"], values["nonce"], values["decision"]))
    parameters = tuple(
        parameter
        for parameter in signature.parameters.values()
        if parameter.kind not in (inspect.Parameter.VAR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
    )
    if parameters and all(
        parameter.name in values or parameter.default is not inspect.Parameter.empty  # pyright: ignore[reportAny]
        for parameter in parameters
    ):
        kwargs = {
            parameter.name: values[parameter.name]
            for parameter in parameters
            if parameter.name in values
        }
        return await _resolve(method(**kwargs))
    order = _positional_order(parameters)
    positional = tuple(values[name] for name in order)
    return await _resolve(method(*positional))


def _positional_order(parameters: tuple[inspect.Parameter, ...]) -> tuple[str, ...]:
    names = {parameter.name for parameter in parameters}
    if "session_id" in names:
        return ("session_id", "approval_id", "nonce", "decision", "now_ms")
    if "response" in names or "choice" in names:
        return ("approval_id", "nonce", "decision")
    if len(parameters) >= 5:
        return ("session_id", "approval_id", "nonce", "decision", "now_ms")
    return ("approval_id", "nonce", "decision")


async def _resolve(value: object) -> object:
    if _awaitable(value):
        return await value
    return value


def _callable(value: object) -> TypeGuard[Callable[..., object]]:
    return callable(value)


def _awaitable(value: object) -> TypeGuard[Awaitable[object]]:
    return inspect.isawaitable(value)


__all__ = ["bind_repository", "invoke_writer"]
