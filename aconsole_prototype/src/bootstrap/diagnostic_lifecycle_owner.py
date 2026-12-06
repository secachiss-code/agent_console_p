"""The one E3 worker published for a project while its command runs."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from application.interfaces.outbound.ci_profile_runner_protocol import ICiProfileRunner
from domain.quality.ci_profile_report_dto import CiProfileReport


@dataclass(slots=True)
class E3Owner:
    """A project-bound runner and the command task that currently uses it."""

    project_id: str
    runner: ICiProfileRunner
    task: asyncio.Task[CiProfileReport] | None = None


__all__ = ["E3Owner"]
