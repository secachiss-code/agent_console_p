"""Typed command bindings and route lookup for the RPC method table."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass

from presentation.transport.rpc_command_dispatch import command_handler

type CommandResult = object | Awaitable[object]
type CommandHandler = Callable[[object, object], CommandResult]
type ParamsType = type | None


@dataclass(frozen=True, slots=True)
class _CommandRoute:
    method: str
    params_type: ParamsType
    binding: str
    arguments: Callable[[object], tuple[object, ...]]
    aliases: tuple[str, ...] = ()
    methods: tuple[str, ...] = ("execute",)


@dataclass(frozen=True, slots=True)
class _ResolvedCommand:
    method: str
    params_type: ParamsType
    handler: CommandHandler


class _CommandBindingError(ValueError):
    """The explicit command table cannot be installed as requested."""


CommandBindingError = _CommandBindingError
CommandSpec = _ResolvedCommand
CommandRoute = _CommandRoute
_MISSING = object()


class CommandBindings:
    """Handlers keyed by RPC method or application use-case name."""

    def __init__(
        self,
        handlers: Mapping[str, object] | None = None,
        *,
        project_id: str | None = None,
        **named: object,
    ) -> None:
        self.handlers: dict[str, object] = dict(handlers or {})
        self.project_id: str | None = project_id
        for key, value in named.items():
            if key in self.handlers:
                raise ValueError(f"duplicate command binding '{key}'")
            self.handlers[key] = value

    def __getitem__(self, key: str) -> object:
        if key in self.handlers:
            return self.handlers[key]
        raise KeyError(key)

    def __getattr__(self, name: str) -> object:
        if name.startswith("_"):
            raise AttributeError(name)
        if name in self.handlers:
            return self.handlers[name]
        raise AttributeError(name)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and key in self.handlers

    def __iter__(self) -> Iterator[str]:
        return iter(self.handlers)

    def __len__(self) -> int:
        return len(self.handlers)

    def get(self, key: str, default: object = None) -> object:
        try:
            return self[key]
        except KeyError:
            return default

    def has(self, route: CommandRoute) -> bool:
        return self.find(route) is not _MISSING

    def find(self, route: CommandRoute) -> object:
        for key in route_keys(route):
            if key in self.handlers:
                return self.handlers[key]
        return _MISSING

    def resolve(
        self,
        routes: Iterable[CommandRoute],
    ) -> tuple[CommandSpec, ...]:
        return tuple(
            resolve_command(self, route) for route in routes if self.has(route)
        )


def route_keys(route: CommandRoute) -> tuple[str, ...]:
    raw = route.method.replace(".", "_")
    snake = re.sub(r"(?<!^)(?=[A-Z])", "_", raw).lower()
    return (route.method, raw, snake, route.binding, *route.aliases)


def resolve_command(bindings: CommandBindings, route: CommandRoute) -> CommandSpec:
    raw = bindings.find(route)
    if raw is _MISSING:
        raise _CommandBindingError(f"RPC method '{route.method}' has no handler")
    return _ResolvedCommand(
        route.method,
        route.params_type,
        command_handler(raw, route, bindings.project_id),
    )


__all__ = [
    "CommandBindingError",
    "CommandBindings",
    "CommandHandler",
    "CommandResult",
    "CommandRoute",
    "CommandSpec",
    "ParamsType",
    "resolve_command",
    "route_keys",
]
