from __future__ import annotations

from typing import Protocol


class IViewChannel(Protocol):
    def publish(self, seq: int, event_json: str) -> None: ...


class IPresenter(Protocol):
    def render(self, snapshot_json: str) -> None: ...


class IMcpTool(Protocol):
    @property
    def name(self) -> str: ...

    def call(self, arguments_json: str) -> str: ...


class IEventRing(Protocol):
    def append(self, event_json: str) -> int: ...

    def catchup(self, since_seq: int) -> tuple[str, ...]: ...
