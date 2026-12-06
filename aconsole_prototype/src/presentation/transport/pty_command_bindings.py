"""Bind the four PTY lifecycle commands to one scoped terminal service.

The router decodes each request into a DTO before a handler runs. The binding
then checks the UUID, geometry, session reference, project, and writer tab in
that order. Only after those checks does it ask the terminal service to create,
resize, subscribe, or stop. A subscription is read-only: it never adds input.

``stop`` is idempotent. After the service has forgotten a PTY, the same writer
may stop it again and the service returns its no-op result.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from application.use_cases.read_app_snapshot import Principal
from contracts.command_dto import (
    PtyCreateParams,
    PtyResizeParams,
    PtyStopParams,
    PtySubscribeParams,
)
from presentation.transport.pty_command_protocol import TerminalService
from presentation.transport.pty_command_scope import (
    as_params,
    geometry,
    pty_id,
    pty_owner,
    require_project,
    require_same_session,
    require_writer,
    session_id,
    session_owner,
)
from presentation.transport.rpc_router import RpcRouter

type _Handler = Callable[[Principal, object], object | Awaitable[object]]
type _ServiceHandler = Callable[[TerminalService, Principal, object], object | Awaitable[object]]

PTY_COMMAND_METHODS: tuple[str, ...] = (
    "pty.create",
    "pty.resize",
    "pty.subscribe",
    "pty.stop",
)
PTY_METHODS = PTY_COMMAND_METHODS

_SERVICE_METHODS: tuple[str, ...] = (
    "owner_of_session",
    "owner_of",
    "create",
    "resize",
    "subscribe",
    "stop",
)


def register_pty_commands(router: RpcRouter, service: TerminalService) -> None:
    """Install all four PTY methods once, or leave the router unchanged."""
    missing = tuple(name for name in _SERVICE_METHODS if not callable(getattr(service, name, None)))
    if missing:
        raise TypeError(f"terminal service lacks: {', '.join(missing)}")
    _precheck(router)
    router.register("pty.create", PtyCreateParams, _bind(service, create_session_terminal))
    router.register("pty.resize", PtyResizeParams, _bind(service, resize_session_terminal))
    router.register(
        "pty.subscribe",
        PtySubscribeParams,
        _bind(service, subscribe_session_terminal),
    )
    router.register("pty.stop", PtyStopParams, _bind(service, stop_session_terminal))


def create_session_terminal(
    service: TerminalService,
    principal: Principal,
    params: object,
) -> object | Awaitable[object]:
    """Create the session PTY after writer authorization."""
    decoded = as_params(params, PtyCreateParams)
    target = session_id(decoded.session_id)
    cols, rows = geometry(decoded.cols, decoded.rows)
    require_writer(principal, session_owner(service, target))
    return service.create(target, cols, rows)


def resize_session_terminal(
    service: TerminalService,
    principal: Principal,
    params: object,
) -> object | Awaitable[object]:
    """Resize a live PTY only for its current writer tab."""
    decoded = as_params(params, PtyResizeParams)
    target = session_id(decoded.session_id)
    terminal = pty_id(decoded.pty_id)
    cols, rows = geometry(decoded.cols, decoded.rows)
    owner = pty_owner(service, terminal)
    require_same_session(owner, target, terminal)
    require_writer(principal, owner)
    return service.resize(target, terminal, cols, rows)


def subscribe_session_terminal(
    service: TerminalService,
    principal: Principal,
    params: object,
) -> object | Awaitable[object]:
    """Attach a project-scoped read subscription without writer rights."""
    decoded = as_params(params, PtySubscribeParams)
    target = session_id(decoded.session_id)
    terminal = pty_id(decoded.pty_id)
    owner = pty_owner(service, terminal)
    require_same_session(owner, target, terminal)
    require_project(principal, owner)
    return service.subscribe(target, terminal)


def stop_session_terminal(
    service: TerminalService,
    principal: Principal,
    params: object,
) -> object | Awaitable[object]:
    """Stop a live PTY, or repeat an already completed stop safely."""
    decoded = as_params(params, PtyStopParams)
    target = session_id(decoded.session_id)
    terminal = pty_id(decoded.pty_id)
    owner = service.owner_of(terminal)
    if owner is None:
        require_writer(principal, session_owner(service, target))
    else:
        require_same_session(owner, target, terminal)
        require_writer(principal, owner)
    return service.stop(target, terminal)


def _bind(service: TerminalService, handler: _ServiceHandler) -> _Handler:
    def dispatch(principal: Principal, params: object) -> object | Awaitable[object]:
        return handler(service, principal, params)

    return dispatch


def _precheck(router: RpcRouter) -> None:
    present = set(router.methods)
    taken = tuple(method for method in PTY_COMMAND_METHODS if method in present)
    duplicate = len(PTY_COMMAND_METHODS) != len(set(PTY_COMMAND_METHODS))
    if taken or duplicate:
        raise ValueError(f"cannot register PTY commands: taken={taken}, duplicate={duplicate}")


__all__ = [
    "PTY_COMMAND_METHODS",
    "PTY_METHODS",
    "create_session_terminal",
    "register_pty_commands",
    "resize_session_terminal",
    "stop_session_terminal",
    "subscribe_session_terminal",
]
