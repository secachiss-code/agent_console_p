"""Capabilities Cursor can honestly advertise before its profile starts.

Cursor exposes no hook, statusline, or structured approval protocol. Its only
approval path is the native question in the terminal, so a mode that needs an
absent protocol is refused before a profile can allocate a PTY.
``with_permissions(native_only=True)`` projects a shared capability set onto
that subset and keeps only modes whose protocol is still available.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from core.errors.aconsole_error import AconsoleError
from core.errors.error_category import ErrorCategory
from core.errors.error_code import ErrorCode

CURSOR_SOURCE = "cursor"
NATIVE = "native"
AUTO_ALLOW = "auto-allow"
NATIVE_PERMISSION = "native"
_NATIVE_MODES = frozenset({NATIVE})
_NATIVE_PERMISSIONS = frozenset({NATIVE_PERMISSION})
_MODE_ALIASES = {
    "automatic": "auto-allow",
    "auto": "auto-allow",
    "auto-approve": "auto-allow",
    "allow": "auto-allow",
    "yolo": "auto-allow",
    "deny": "auto-allow",
    "manual": NATIVE,
    "terminal": NATIVE,
    "native-approval": NATIVE,
}
_MODE_PROTOCOLS = {
    "auto-allow": "approval_protocol",
    "full-auto": "approval_protocol",
    "hooks": "hooks",
    "stream": "stream_json",
    "stream-json": "stream_json",
}


@dataclass(frozen=True, slots=True)
class AgentCapabilities:
    """The modes and protocols one agent may use without pretending."""

    agent: str = CURSOR_SOURCE
    modes: frozenset[str] = _NATIVE_MODES
    permissions: frozenset[str] = _NATIVE_PERMISSIONS
    features: frozenset[str] = frozenset(
        {"limits", "mcp_http", "native_approval", "resume", "screen_fallback"}
    )
    protocols: frozenset[str] = frozenset()
    missing_protocols: frozenset[str] = frozenset(
        {"approval_protocol", "hooks", "statusline", "stream_json"}
    )
    native_only: bool = True

    def __post_init__(self) -> None:
        modes = frozenset(_canonical_mode(mode) for mode in self.modes if _text(mode))
        permissions = frozenset(_text(item) for item in self.permissions if _text(item))
        if self.native_only:
            modes &= _NATIVE_MODES
            permissions &= _NATIVE_PERMISSIONS
        object.__setattr__(self, "modes", modes)
        object.__setattr__(self, "permissions", permissions)

    @property
    def approval_modes(self) -> frozenset[str]:
        """Alias used by profile pickers that name the approval selector."""
        return self.modes

    @property
    def approval_mode(self) -> str:
        """The single approval mode this projection permits."""
        return "native_only" if self.native_only else next(iter(self.modes), "")

    @property
    def capabilities(self) -> frozenset[str]:
        """Flat set for clients that render feature and mode names together."""
        return self.names()

    def names(self) -> frozenset[str]:
        """All advertised names without duplicates."""
        return self.features | self.modes | self.permissions

    def supports_mode(self, mode: str) -> bool:
        """Whether ``mode`` is advertised and every protocol it needs exists."""
        canonical = _canonical_mode(mode)
        if canonical not in self.modes:
            return False
        required = _MODE_PROTOCOLS.get(canonical)
        if required is None:
            return canonical == NATIVE and NATIVE_PERMISSION in self.permissions
        return required not in self.missing_protocols and required in self.protocols

    def allows_mode(self, mode: str) -> bool:
        """Readable alias for :meth:`supports_mode`."""
        return self.supports_mode(mode)

    def mode_supported(self, mode: str) -> bool:
        """Readable alias for :meth:`supports_mode`."""
        return self.supports_mode(mode)

    def require_mode(self, mode: str) -> str:
        """Return the canonical mode, or refuse it before any process starts."""
        canonical = _canonical_mode(mode)
        if self.supports_mode(mode):
            return canonical
        required = _MODE_PROTOCOLS.get(canonical)
        details: dict[str, object] = {
            "check": "mode",
            "agent": self.agent,
            "mode": _text(mode) or "",
            "supported": sorted(self.modes),
            "native_only": self.native_only,
        }
        if required is not None:
            details["required_protocol"] = required
            details["missing_protocols"] = sorted(self.missing_protocols)
        raise AconsoleError(
            code=ErrorCode.POLICY_UNSUPPORTED,
            category=ErrorCategory.SECURITY,
            message=f"{self.agent} does not support approval mode '{details['mode']}'",
            hint="Use native terminal approval; automatic Allow needs an approval protocol",
            details=details,
        )

    def with_permissions(
        self,
        *,
        native_only: bool = False,
        permissions: Iterable[object] | None = None,
        modes: Iterable[object] | None = None,
    ) -> AgentCapabilities:
        """Project these capabilities onto an allowed permission subset."""
        allowed_permissions = (
            self.permissions
            if permissions is None
            else frozenset(_text(item) for item in permissions if _text(item))
        )
        allowed_modes = (
            self.modes
            if modes is None
            else frozenset(_canonical_mode(item) for item in modes if _text(item))
        )
        if native_only:
            allowed_permissions &= _NATIVE_PERMISSIONS
            allowed_modes &= _NATIVE_MODES
        else:
            allowed_modes = frozenset(
                mode for mode in allowed_modes if self._protocol_available(mode)
            )
        return replace(
            self,
            modes=allowed_modes,
            permissions=allowed_permissions,
            native_only=native_only,
        )

    def _protocol_available(self, mode: str) -> bool:
        required = _MODE_PROTOCOLS.get(mode)
        if required is None:
            return mode == NATIVE
        return required not in self.missing_protocols and required in self.protocols


def _canonical_mode(value: object) -> str:
    text = _text(value)
    if text is None:
        return ""
    key = text.casefold().replace("_", "-")
    key = _MODE_ALIASES.get(key, key)
    if key == "native-only":
        return NATIVE
    return key


def _text(value: object) -> str | None:
    if isinstance(value, str):
        stripped = value.strip()
        return stripped or None
    return None


CURSOR_CAPABILITIES = AgentCapabilities()

__all__ = [
    "AUTO_ALLOW",
    "AgentCapabilities",
    "CURSOR_CAPABILITIES",
    "CURSOR_SOURCE",
    "NATIVE",
    "NATIVE_PERMISSION",
]
