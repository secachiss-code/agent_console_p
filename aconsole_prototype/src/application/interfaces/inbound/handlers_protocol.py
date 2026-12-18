from __future__ import annotations

from typing import Protocol


class ICommandHandler(Protocol):
    def handle(self, command_name: str, payload: str) -> str: ...


class IQueryHandler(Protocol):
    def query(self, _query_name: str, payload: str) -> str: ...


class IExecutionOrchestrator(Protocol):
    def start(self, session_id: str, node_id: str) -> None: ...
