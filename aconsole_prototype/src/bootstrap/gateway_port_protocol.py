"""Ports exchanged between the E0 runtime and its transport adapter."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from bootstrap.app_config import AppConfig


@dataclass(frozen=True, slots=True)
class LoopbackEndpoint:
    """The address an E0 listener actually bound."""

    host: str
    port: int

    @property
    def address(self) -> tuple[str, int]:
        return (self.host, self.port)

    @property
    def base_url(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"

    @property
    def websocket_url(self) -> str:
        return self.base_url.replace("http://", "ws://", 1) + "/ws"

    def __iter__(self) -> Iterator[str | int]:
        yield self.host
        yield self.port


class GatewayPort(Protocol):
    """One bound transport that serves E0 health, snapshot, and WS frames."""

    async def start(self, config: AppConfig) -> LoopbackEndpoint: ...

    async def aclose(self) -> None: ...


__all__ = ["GatewayPort", "LoopbackEndpoint"]
