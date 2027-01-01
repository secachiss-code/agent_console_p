from __future__ import annotations

from typing import Protocol


class IViewChannel(Protocol):
    def publish(self, seq: int, event_json: str) -> None:
        del event_json  # Protocol stub: the name is part of the contract.


class IPresenter(Protocol):
    def render(self, snapshot_json: str) -> None:
        del snapshot_json  # Protocol stub: the name is part of the contract.


class IMcpTool(Protocol):
    @property
    def name(self) -> str: ...

    def call(self, arguments_json: str) -> str:
        del arguments_json  # Protocol stub: the name is part of the contract.
        raise NotImplementedError


class IEventRing(Protocol):
    def append(self, event_json: str) -> int: ...

    def catchup(self, since_seq: int) -> tuple[str, ...]: ...
