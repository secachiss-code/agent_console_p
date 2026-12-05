"""Profile approval policy consumed before a PTY is allocated."""

from __future__ import annotations

from dataclasses import dataclass

from bootstrap.ingest_enums import HookPolicy


@dataclass(frozen=True, slots=True)
class ProfilePolicy:
    """The subset of an agent profile that decides whether PTY may start."""

    name: str = "profile"
    hooks_required: bool = False
    native_approval: bool = True
    hook_policy: HookPolicy | None = None

    @property
    def requires_hooks(self) -> bool:
        return self.hooks_required or self.hook_policy is HookPolicy.REQUIRED

    @classmethod
    def native_only(cls, name: str = "native-only") -> ProfilePolicy:
        return cls(name=name, hooks_required=False, native_approval=True)

    @classmethod
    def hook_required(cls, name: str = "hook-required") -> ProfilePolicy:
        return cls(
            name=name,
            hooks_required=True,
            native_approval=False,
            hook_policy=HookPolicy.REQUIRED,
        )


__all__ = ["ProfilePolicy"]
