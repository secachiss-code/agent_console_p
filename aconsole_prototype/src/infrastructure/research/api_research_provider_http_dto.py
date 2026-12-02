"""HTTP values kept apart from the research result DTO.

``HttpRequest`` is what the provider hands to the injected port and
``HttpResponse`` is what the port returns. Both share the same transport error
types so the adapter can distinguish a temporary failure from a bad response.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class HttpRequest:
    """One request handed to the injected HTTP port."""

    url: str
    body: bytes = b""
    method: str = "POST"
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        frozen: dict[str, str] = {key: value for key, value in self.headers.items()}
        object.__setattr__(self, "headers", MappingProxyType(frozen))


@dataclass(frozen=True, slots=True)
class HttpResponse:
    """The status and body returned by the HTTP port."""

    status: int
    body: bytes | str = b""
    headers: Mapping[str, str] = field(default_factory=dict[str, str])

    def __post_init__(self) -> None:
        frozen: dict[str, str] = {key: value for key, value in self.headers.items()}
        object.__setattr__(self, "headers", MappingProxyType(frozen))

    @property
    def text(self) -> str:
        """Decode a byte body as UTF-8, replacing malformed input."""
        if isinstance(self.body, bytes):
            return self.body.decode("utf-8", "replace")
        return self.body


class TransportError(Exception):
    """A temporary transport failure that may be retried."""


class TransportTimeout(TransportError):
    """A transport call did not finish before the effective deadline."""


__all__ = [
    "HttpRequest",
    "HttpResponse",
    "TransportError",
    "TransportTimeout",
]
