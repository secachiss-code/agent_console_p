"""Dispatch one decoded JSON-RPC request to its typed handler.

T02 validates the JSON-RPC envelope and leaves ``params`` as ``msgspec.Raw``.
This router owns the method table: each live method is bound once to a params
DTO and a handler. ``route`` decodes the raw params strictly into that DTO,
checks the confirmed principal's project scope, and only then calls the
handler with ``(principal, params)``.

A decode failure or a scope mismatch produces an error reply and never reaches
the handler. A handler may raise ``AconsoleError``; its code and hint are
carried back with the same request id. A notification executes the handler but
returns ``None``, as JSON-RPC requires.

The principal is the value T03 already confirmed. The project check below is a
second barrier: a params DTO that names another project cannot reach a
project-scoped use case. ``control`` methods manage projects, so they may name
any of them and check the caller themselves. Every other method runs inside
``guard``, where the daemon admits or refuses commands of a project.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from typing import NoReturn, cast

import msgspec

from application.use_cases.read_app_snapshot import Principal
from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode
from presentation.transport.rpc_decoder import RpcId, RpcRequest

Handler = Callable[[Principal, object], object | Awaitable[object]]
ParamsType = type | None
type Guard = Callable[[Principal, str], AbstractContextManager[None]]


@dataclass(frozen=True, slots=True)
class RpcReply:
    """One JSON-RPC response. ``error`` and ``result`` are exclusive."""

    request_id: RpcId
    result: object = None
    error: AconsoleError | None = None

    @property
    def id(self) -> RpcId:
        """Alias used by the wire layer when it writes the envelope."""
        return self.request_id

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass(frozen=True, slots=True)
class _Binding:
    params_type: ParamsType
    handler: Handler
    control: bool = False


class RpcRouter:
    """Typed method table behind the JSON-RPC transport."""

    def __init__(self, guard: Guard | None = None,
                 refuse: Callable[[], AconsoleError | None] | None = None) -> None:
        self._guard: Guard = guard or (lambda _principal, _method: nullcontext())
        # Asked before every method, control ones included: a stopping daemon takes none.
        self._refuse: Callable[[], AconsoleError | None] = refuse or (lambda: None)
        self._bindings: dict[str, _Binding] = {}

    def register(
        self, method: str, params_type: ParamsType, handler: Handler, *, control: bool = False,
    ) -> None:
        """Bind ``method`` once. T11 supplies the params DTO and use case."""
        if not method:
            raise ValueError("RPC method must not be empty")
        if method in self._bindings:
            raise ValueError(f"RPC method '{method}' is already registered")
        self._bindings[method] = _Binding(params_type, handler, control)

    def is_control(self, method: str) -> bool:
        """Control commands may take long and must not hold up their connection."""
        binding = self._bindings.get(method)
        return binding is not None and binding.control

    @property
    def methods(self) -> tuple[str, ...]:
        """Registered names, in registration order."""
        return tuple(self._bindings)

    async def route(self, principal: Principal, request: RpcRequest) -> RpcReply | None:
        """Decode params, authorize scope, then dispatch one request."""
        binding = self._bindings.get(request.method)
        if binding is None:
            error = _method_not_found(request.method)
            return None if request.notification else RpcReply(request.request_id, error=error)
        try:
            if (refusal := self._refuse()) is not None:
                raise refusal
            params = _decode_params(binding.params_type, request.params)
            if not binding.control:
                _require_scope(principal, params)
        except AconsoleError as error:
            return None if request.notification else RpcReply(request.request_id, error=error)
        try:
            with nullcontext() if binding.control else self._guard(principal, request.method):
                result = await _invoke(binding.handler, principal, params)
        except AconsoleError as error:
            return None if request.notification else RpcReply(request.request_id, error=error)
        if request.notification:
            return None
        return RpcReply(request.request_id, result=result)


async def _invoke(handler: Handler, principal: Principal, params: object) -> object:
    value = handler(principal, params)
    if inspect.isawaitable(value):
        return await value
    return value


def _decode_params(params_type: ParamsType, raw: msgspec.Raw | None) -> object:
    if params_type is None:
        if raw is None:
            return None
        try:
            return msgspec.json.decode(raw, type=dict[str, object])
        except (msgspec.DecodeError, TypeError, ValueError, RecursionError):
            _invalid_params("params must be an object")
    frame = b"{}" if raw is None else raw
    try:
        decoded: object = msgspec.json.decode(  # pyright: ignore[reportUnknownVariableType]
            frame, type=params_type,
        )
    except (msgspec.DecodeError, TypeError, ValueError, RecursionError) as error:
        _invalid_params(f"params do not match the method DTO: {error}")
    return decoded  # pyright: ignore[reportUnknownVariableType]


def _require_scope(principal: Principal, params: object) -> None:
    requested = _field(params, "project_id")
    owned = _field(principal, "project_id")
    if isinstance(requested, str) and isinstance(owned, str) and requested != owned:
        raise AconsoleError(
            code=ErrorCode.INGEST_UNAUTHORIZED,
            category=ErrorCategory.SECURITY,
            message=f"principal cannot read project {requested}",
            details={"check": "project", "project_id": requested},
        )


def _field(value: object, name: str) -> object:
    if isinstance(value, Mapping):
        mapping = cast("Mapping[str, object]", value)
        return mapping.get(name)
    return getattr(value, name, None)


def _method_not_found(method: str) -> AconsoleError:
    return AconsoleError(
        code=ErrorCode.METHOD_NOT_FOUND,
        category=ErrorCategory.VALIDATION,
        message=f"RPC method '{method}' not found",
        hint="Register the method before routing it",
        details={"check": "method"},
    )


def _invalid_params(message: str) -> NoReturn:
    raise AconsoleError(
        code=ErrorCode.INVALID_PARAMS,
        category=ErrorCategory.VALIDATION,
        message=message,
        hint="Send params matching the method DTO",
        details={"check": "params"},
    )


__all__ = ["RpcId", "RpcReply", "RpcRouter"]
