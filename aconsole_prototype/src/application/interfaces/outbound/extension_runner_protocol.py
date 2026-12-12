"""The port through which the queue runs one check of any extension."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from domain.analysis.analysis_dto import EnabledCheck, FileRecord, Report
from domain.analysis.analysis_enums import RunState


@dataclass(frozen=True, slots=True)
class RunJob:
    """``files`` are analysed; ``inputs`` are only readable, such as configuration."""

    check: EnabledCheck
    files: tuple[FileRecord, ...]
    inputs: tuple[FileRecord, ...]
    revision: int


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """``changed`` names files whose bytes no longer matched the job; they were not run."""

    state: RunState
    reason: str = ""
    report: Report = field(default_factory=Report)
    changed: frozenset[str] = frozenset()


class IExtensionRunner(Protocol):
    async def run(self, job: RunJob) -> RunOutcome: ...
