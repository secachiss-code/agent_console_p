"""The configured agent profile admitted before a PTY is allocated.

P13 reads the profile selected by K07. The profile keeps its exec vector on
the guest side, the capabilities it advertises, its environment allowlist for
P14, and the approval policy T15 consults. Aliases such as ``command_path``
and ``approval_mode`` are accepted because the settings registry stores those
names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TypeGuard

from bootstrap.ingest_enums import HookPolicy

_NATIVE = "native"
_REQUIRED_POLICIES = frozenset({"required", "hook", "hooks", "hook-required"})
_FALSE = frozenset({"", "0", "false", "no", "off", "unavailable", "disabled"})


@dataclass(frozen=True, slots=True)
class AgentProfile:
    """One configured CLI that may be launched in a session worktree."""

    profile_id: str = ""
    argv: tuple[str, ...] = ()
    name: str = ""
    display_name: str = ""
    provider_id: str = ""
    command_path: str = ""
    args: tuple[str, ...] = ()
    executable: str = ""
    capabilities: frozenset[str] = frozenset()
    required_capabilities: frozenset[str] = frozenset()
    allowed_env: frozenset[str] = frozenset()
    hook_policy: object | None = None
    approval_mode: object | None = None
    hooks_required: bool = False
    mode: str = _NATIVE
    supported_modes: frozenset[str] = frozenset()
    available: bool = True

    def __post_init__(self) -> None:
        profile_id = _text(self.profile_id) or _text(self.name) or _text(self.display_name)
        if profile_id is None:
            raise ValueError("an agent profile needs an id or name")
        name = _text(self.name) or _text(self.display_name) or profile_id
        display_name = _text(self.display_name) or name
        argv = _exec_vector(self.argv, self.command_path, self.args, self.executable)
        executable = _text(self.executable) or argv[0]
        if executable != argv[0]:
            raise ValueError("profile executable is not the first argv item")
        object.__setattr__(self, "profile_id", profile_id)
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "display_name", display_name)
        object.__setattr__(self, "provider_id", _text(self.provider_id) or profile_id)
        object.__setattr__(self, "argv", argv)
        object.__setattr__(self, "executable", executable)
        object.__setattr__(self, "capabilities", _capabilities(self.capabilities))
        object.__setattr__(
            self,
            "required_capabilities",
            _capabilities(self.required_capabilities),
        )
        object.__setattr__(self, "allowed_env", _names(self.allowed_env))
        object.__setattr__(self, "supported_modes", _modes(self.supported_modes))
        object.__setattr__(self, "mode", _text(self.mode) or _NATIVE)
        object.__setattr__(self, "hooks_required", _flag(self.hooks_required))
        object.__setattr__(self, "available", _flag(self.available, default=True))
        policy = self.hook_policy if self.hook_policy is not None else self.approval_mode
        object.__setattr__(self, "hook_policy", policy)
        object.__setattr__(self, "approval_mode", policy)

    @property
    def id(self) -> str:
        """Alias for the configured profile key."""
        return self.profile_id

    @property
    def provider(self) -> str:
        """Alias for the provider key."""
        return self.provider_id

    @property
    def requires_hooks(self) -> bool:
        """Whether the profile cannot start without the optional Ingest."""
        policy = self.hook_policy
        if isinstance(policy, HookPolicy):
            return policy is HookPolicy.REQUIRED
        if isinstance(policy, str) and policy.casefold() in _REQUIRED_POLICIES:
            return True
        return self.hooks_required

    @property
    def mode_supported(self) -> bool:
        """Whether the requested approval mode is advertised by the profile."""
        return not self.supported_modes or self.mode.casefold() in self.supported_modes


def _exec_vector(
    raw_argv: object,
    command_path: object,
    raw_args: object,
    executable: object,
) -> tuple[str, ...]:
    argv = _strings(raw_argv)
    command = _text(command_path) or _text(executable)
    args = _strings(raw_args)
    if argv:
        if command is not None and command != argv[0]:
            raise ValueError("profile command path is not the first argv item")
        if args and args != argv[1:]:
            raise ValueError("profile arguments are not the rest of argv")
        return argv
    if command is None:
        raise ValueError("an agent profile needs an executable")
    return (command, *args)


def _strings(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        item = _text(value)
        return () if item is None else (item,)
    if not _iterable(value):
        raise ValueError("profile argv must be a sequence of strings")
    found: list[str] = []
    for entry in value:
        item = _text(entry)
        if item is None or "\x00" in item:
            raise ValueError("profile argv contains an invalid item")
        found.append(item)
    return tuple(found)


def _capabilities(value: object) -> frozenset[str]:
    if value is None:
        return frozenset()
    if _mapping(value):
        found = {
            item
            for key, enabled in value.items()
            if (item := _text(key)) is not None and _flag(enabled)
        }
        return frozenset(found)
    return _names(value)


def _names(value: object) -> frozenset[str]:
    if value is None:
        return frozenset()
    if isinstance(value, str):
        item = _text(value)
        return frozenset() if item is None else frozenset({item})
    if _mapping(value):
        return frozenset(item for key in value if (item := _text(key)) is not None)
    if not _iterable(value):
        raise ValueError("profile list must contain strings")
    return frozenset(item for entry in value if (item := _text(entry)) is not None)


def _modes(value: object) -> frozenset[str]:
    return frozenset(item.casefold() for item in _names(value))


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


def _flag(value: object, *, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.casefold() not in _FALSE
    return bool(value)


def _mapping(value: object) -> TypeGuard[Mapping[object, object]]:
    return isinstance(value, Mapping)


def _iterable(value: object) -> TypeGuard[Iterable[object]]:
    return isinstance(value, Iterable) and not isinstance(value, (str, bytes, bytearray))


__all__ = ["AgentProfile"]
