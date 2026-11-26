from __future__ import annotations

from typing import Protocol


class ILogger(Protocol):
    def info(self, message: str) -> None: ...

    def error(self, message: str) -> None: ...


class IUnitOfWork(Protocol):
    def commit(self) -> None: ...

    def rollback(self) -> None: ...


class IGitRunner(Protocol):
    def run(self, argv: tuple[str, ...]) -> tuple[int, str, str]: ...


class ICheckProvider(Protocol):
    """One synchronous exit code.

    I18 does not extend this port. A profile run is ``ICiProfileRunner``:
    it receives the verified profile, AnalysisTarget, and a deadline, and it
    returns stage status, bounded output, and findings. Timeout is a status
    on that result, not an exit code from this method.
    """

    def run(self, name: str, argv: tuple[str, ...]) -> int: ...


class IResearchBridge(Protocol):
    def query(self, prompt: str) -> str: ...
